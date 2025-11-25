# backend/chat_agent.py
import os, json, re
from typing import Literal, Optional
from pydantic import BaseModel, Field
from datetime import datetime
from dateutil import parser as dateparser

from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.prompts import ChatPromptTemplate

# ----- Esquema de ação estruturada -----
class ChatAction(BaseModel):
    # inclui "none" para fallback seguro
    action: Literal["create", "list", "update", "complete", "delete", "plot", "none"]
    title: Optional[str] = None
    description: Optional[str] = None
    priority: Optional[int] = None
    due_iso: Optional[str] = None
    task_id: Optional[int] = None
    update_field: Optional[Literal["titulo", "descricao", "prioridade", "data_limite"]] = None
    update_value: Optional[str] = None
    filters: Optional[dict] = Field(default_factory=dict)


# --- PROMPT (agora com data atual dinâmica) ---
_SYSTEM = """
És um orquestrador de tarefas.
Deves devolver APENAS um JSON válido, sem texto extra.

Hoje é {today} (formato ISO: YYYY-MM-DDTHH:MM:SS).
Todas as datas relativas (por exemplo: "amanhã", "daqui a uma semana",
"próxima sexta-feira") devem ser calculadas com base nesta data de hoje.

Formato EXATO (todas as chaves devem existir; valores podem ser null):
{{
  "action": "create|list|update|complete|delete|plot|none",
  "title": null,
  "description": null,
  "priority": null,
  "due_iso": null,
  "task_id": null,
  "update_field": null,
  "update_value": null,
  "filters": null
}}

Regras:
- Criar:
  - "action": "create"
  - "title": título da tarefa (obrigatório se for criação)
  - "description": descrição (opcional)
  - "priority": inteiro 1, 2 ou 3 (1 baixa, 3 alta)
  - "due_iso": data/hora de conclusão, em ISO 8601 COMPLETO (YYYY-MM-DDTHH:MM:SS),
    calculado a partir de {today} se o utilizador usar linguajar relativo ("amanhã", etc).

- Listar (ex.: "tarefas de amanhã", "tarefas para a próxima semana"):
  - "action": "list"
  - "filters": {{
      "status": null | "todo" | "done",
      "date_from": "YYYY-MM-DDTHH:MM:SS" ou null,
      "date_to": "YYYY-MM-DDTHH:MM:SS" ou null
    }}
  - Usa sempre datas ISO completas, calculadas a partir de {today}.

- Concluir:
  - "action": "complete"
  - Tentar identificar a tarefa por "task_id" se o utilizador disser um número.
  - Se não houver número mas houver título claro, usar "title" com o texto do título.

- Atualizar (ex.: adiar por uma semana, mudar título, etc.):
  - "action": "update"
  - Identificação da tarefa: "task_id" (se houver número) ou "title" (texto que identifica a tarefa).
  - "update_field": "data_limite" | "titulo" | "descricao" | "prioridade"
  - "update_value":
      - Se "update_field" == "data_limite": devolver SEMPRE uma data ISO (YYYY-MM-DDTHH:MM:SS),
        já calculada a partir de {today}.
      - Se for "prioridade": devolve um inteiro 1, 2 ou 3.
      - Caso contrário, o novo texto.

- Excluir:
  - "action": "delete"
  - Preferir "task_id" se o utilizador disser um número.
  - Senão usa "title" com o texto do título.

- Gráfico:
  - "action": "plot" quando o utilizador pedir gráficos/estatísticas de tarefas.

- Se a mensagem não for sobre tarefas (por exemplo, só pergunta sobre um PDF),
  devolve:
  - "action": "none"
  - e mantém as outras chaves a null.

Responde APENAS com um único JSON, sem comentários, sem texto antes ou depois.
"""

_PROMPT = ChatPromptTemplate.from_messages(
    [
        ("system", _SYSTEM),
        ("human", "Mensagem do utilizador: {user_msg}\nResponde APENAS com o JSON acima, sem comentários."),
    ]
)


def llm() -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=os.getenv("MODEL_NAME", "gemini-2.5-flash"),
        api_key=os.getenv("GEMINI_API_KEY"),
    )


def _coerce_to_action(obj: dict) -> ChatAction:
    """Garante todas as chaves exigidas e tipagem compatível com ChatAction."""
    base = {
        "action": "none",
        "title": None,
        "description": None,
        "priority": None,
        "due_iso": None,
        "task_id": None,
        "update_field": None,
        "update_value": None,
        "filters": None,
    }
    base.update({k: obj.get(k, base[k]) for k in base.keys()})
    return ChatAction(**base)


def plan_action(user_msg: str) -> ChatAction:
    chain = _PROMPT | llm()
    # data atual real da máquina
    today_str = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

    resp = chain.invoke({"user_msg": user_msg, "today": today_str})
    text = resp.content if hasattr(resp, "content") else str(resp)
    text = text.strip()

    # remover cercas de código, se vierem
    if text.startswith("```"):
        text = text.strip("` \n")
        if text.lower().startswith("json"):
            text = text[4:].strip()

    # 1) Tenta JSON direto
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return _coerce_to_action(obj)
    except Exception:
        pass

    # 2) Extrai primeiro bloco {...}
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return _coerce_to_action(obj)
        except Exception:
            pass

    # 3) Fallback seguro
    return ChatAction(action="none")


def normalize_due(due_iso: Optional[str]) -> Optional[str]:
    """Normaliza uma string ISO (do LLM). Se não for ISO válido, devolve None."""
    if not due_iso:
        return None
    try:
        dt = dateparser.isoparse(due_iso)
        return dt.isoformat()
    except Exception:
        return None
