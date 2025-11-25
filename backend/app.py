# backend/app.py
from dotenv import load_dotenv
load_dotenv()

import io
import base64
import matplotlib.pyplot as plt
import pandas as pd
import os
from datetime import datetime
from dateutil import parser as dateparser

from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .db import Base, engine, get_session
from . import crud
from .plots import plot_status
from .chat_agent import plan_action, normalize_due
from .pdf_qa import (
    build_index_from_pdf, list_collections, delete_collection, rename_collection,
    answer_query,
)
from .models import Task, StatusEnum
from .crud import find_task_by_title

app = FastAPI(title="ToDo Assistant API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --------- MEMÓRIA DE CONFIRMAÇÃO (edição/apagar concluídas) ----------
# chave: user_id -> { "type": "update"|"delete", "task_id": int, "payload": dict|None }
CONFIRMATIONS: dict[str, dict] = {}

# ---------- MODELOS ----------
class TaskCreate(BaseModel):
    user_id: str = "demo"
    titulo: str
    descricao: str = ""
    prioridade: int = 2
    data_limite: str | None = None  # ISO string opcional


class TaskUpdate(BaseModel):
    titulo: str | None = None
    descricao: str | None = None
    prioridade: int | None = None
    data_limite: str | None = None
    status: str | None = None


class TaskOut(BaseModel):
    id: int
    user_id: str
    titulo: str
    descricao: str
    prioridade: int
    status: str
    data_limite: datetime | None = None
    criado_em: datetime
    atualizado_em: datetime
    concluido_em: datetime | None = None

    class Config:
        from_attributes = True


class ConversationCreate(BaseModel):
    user_id: str = "demo"
    titulo: str = "Nova conversa"


class ConversationOut(BaseModel):
    id: int
    user_id: str
    titulo: str
    criado_em: str

    class Config:
        from_attributes = True


class MessageCreate(BaseModel):
    role: str
    content: str


class MessageOut(BaseModel):
    id: int
    conversation_id: int
    role: str
    content: str
    created_at: str

    class Config:
        from_attributes = True


class ChatRequest(BaseModel):
    user_id: str = "demo"
    conversation_id: int | None = None
    message: str


class PDFChatRequest(BaseModel):
    user_id: str = "demo"
    collection: str
    question: str


class RenameReq(BaseModel):
    user_id: str = "demo"
    old: str
    new: str


class AssistantRequest(BaseModel):
    user_id: str = "demo"
    message: str
    collection: str | None = None   # "__TASKS__" força modo tarefas

# ---------- FUNÇÕES AUXILIARES DE GRÁFICO ----------

def tasks_to_dataframe(tasks: list[Task]) -> pd.DataFrame:
    rows = []
    for t in tasks:
        rows.append({
            "id": t.id,
            "titulo": t.titulo,
            "status": t.status.value if hasattr(t.status, "value") else str(t.status),
            "data_limite": t.data_limite
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df["data_limite"] = pd.to_datetime(df["data_limite"], errors="coerce")
        df["date"] = df["data_limite"].dt.date
    return df


def fig_to_base64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    buf.seek(0)
    b64 = base64.b64encode(buf.read()).decode("utf-8")
    plt.close(fig)
    return b64


def plot_status_bar(tasks: list[Task]) -> str:
    df = tasks_to_dataframe(tasks)
    if df.empty:
        fig, ax = plt.subplots()
        ax.text(0.5, 0.5, "Sem tarefas", ha="center", va="center")
        ax.axis("off")
        return fig_to_base64(fig)

    counts = df["status"].value_counts().sort_index()
    fig, ax = plt.subplots()
    counts.plot(kind="bar", ax=ax)
    ax.set_xlabel("Status")
    ax.set_ylabel("Nº de tarefas")
    ax.set_title("Tarefas por status")
    return fig_to_base64(fig)


def plot_status_pie(tasks: list[Task]) -> str:
    df = tasks_to_dataframe(tasks)
    if df.empty:
        fig, ax = plt.subplots()
        ax.text(0.5, 0.5, "Sem tarefas", ha="center", va="center")
        ax.axis("off")
        return fig_to_base64(fig)

    counts = df["status"].value_counts()
    fig, ax = plt.subplots()
    ax.pie(counts.values, labels=counts.index, autopct="%1.0f%%")
    ax.set_title("Distribuição de tarefas por status")
    return fig_to_base64(fig)


def plot_tasks_per_day(tasks: list[Task], month_hint: str | None = None) -> str:
    """
    month_hint tipo '11/2025' para filtrar por mês (opcional).
    """
    df = tasks_to_dataframe(tasks)
    if df.empty:
        fig, ax = plt.subplots()
        ax.text(0.5, 0.5, "Sem tarefas", ha="center", va="center")
        ax.axis("off")
        return fig_to_base64(fig)

    if month_hint:
        # month_hint no formato mm/AAAA
        try:
            m, y = month_hint.split("/")
            y = int(y)
            m = int(m)
            mask = (df["data_limite"].dt.month == m) & (df["data_limite"].dt.year == y)
            df = df[mask]
        except Exception:
            pass

    if df.empty:
        fig, ax = plt.subplots()
        ax.text(0.5, 0.5, "Sem tarefas no período", ha="center", va="center")
        ax.axis("off")
        return fig_to_base64(fig)

    counts = df.groupby("date")["id"].count()
    fig, ax = plt.subplots()
    counts.plot(kind="bar", ax=ax)
    ax.set_xlabel("Dia")
    ax.set_ylabel("Nº de tarefas")
    ax.set_title("Nº de tarefas por dia")
    return fig_to_base64(fig)

# ---------- ASSISTANT UNIFICADO ----------
@app.post("/assistant")
async def assistant_endpoint(
    req: AssistantRequest,
    db: AsyncSession = Depends(get_session),
):
    """
    1) Se houver operação pendente de confirmação (tarefa concluída), trata 'sim/não'.
    2) Caso contrário, usa LLM → plan_action para tarefas ou PDF (RAG).
    """
    user_id = req.user_id
    msg_raw = req.message.strip()
    msg_low = msg_raw.lower()
    force_tasks = (req.collection == "__TASKS__")

    # ---------- 1) MODO CONFIRMAÇÃO (edição/apagar concluída) ----------
    if user_id in CONFIRMATIONS:
        conf = CONFIRMATIONS[user_id]

        if msg_low in ("sim", "confirmo", "yes", "y"):
            # CONFIRMADO
            if conf["type"] == "delete":
                task_id = conf["task_id"]
                ok = await crud.delete_task(db, task_id)
                CONFIRMATIONS.pop(user_id, None)
                return {
                    "mode": "tasks",
                    "ok": ok,
                    "message": "Tarefa excluída." if ok else "Task não encontrada.",
                }

            elif conf["type"] == "update":
                task_id = conf["task_id"]
                payload = conf.get("payload", {})
                # normaliza data se houver
                if "data_limite" in payload and payload["data_limite"]:
                    payload["data_limite"] = normalize_due(payload["data_limite"])
                t = await crud.update_task(db, task_id, payload)
                CONFIRMATIONS.pop(user_id, None)
                if not t:
                    return {"mode": "tasks", "ok": False, "message": "Task não encontrada."}
                return {
                    "mode": "tasks",
                    "ok": True,
                    "message": f"Tarefa #{t.id} atualizada.",
                }

        elif msg_low in ("não", "nao", "n", "cancelar", "cancel"):
            # CANCELADO
            CONFIRMATIONS.pop(user_id, None)
            return {
                "mode": "tasks",
                "ok": True,
                "message": "OK, alteração cancelada.",
            }

        # resposta inválida → volta a pedir
        return {
            "mode": "tasks",
            "ok": False,
            "message": "Responda por favor 'sim' ou 'não' para confirmar a alteração desta atividade concluída.",
        }

    # ---------- 2) Atalho: “apaga todas as tarefas” ----------
    if "apaga todas as tarefas" in msg_low or "apagar todas as tarefas" in msg_low:
        tasks = await crud.list_tasks(db, user_id=req.user_id)
        deleted = 0
        for t in tasks:
            ok = await crud.delete_task(db, t.id)
            if ok:
                deleted += 1
        return {
            "mode": "tasks",
            "ok": True,
            "message": f"Foram apagadas {deleted} tarefas.",
        }

    # ---------- 3) LLM → plan_action ----------
    try:
        act = plan_action(msg_raw)
    except Exception as e:
        return {"mode": "none", "ok": False, "message": f"Plano falhou: {str(e)}"}

    # normaliza datas relativas (se vier algo em due_iso)
    if getattr(act, "due_iso", None):
        act.due_iso = normalize_due(act.due_iso)

    # tenta resolver task_id por título quando faltar
    if getattr(act, "action", None) in ("complete", "delete", "update"):
        if not getattr(act, "task_id", None) and getattr(act, "title", None):
            tmatch = await find_task_by_title(db, req.user_id, act.title)
            if tmatch:
                act.task_id = tmatch.id

    # ---------- 4) Ações de tarefas ----------
    if act.action == "create":
        t = await crud.create_task(
            db,
            req.user_id,
            act.title or "(sem título)",
            act.description or "",
            int(act.priority or 2),
            act.due_iso,
        )
        return {
            "mode": "tasks",
            "ok": True,
            "message": f"Tarefa criada #{t.id}: {t.titulo}",
        }

    elif act.action == "list":
        df = dtf = None
        if getattr(act, "filters", None):
            df = normalize_due(act.filters.get("date_from"))
            dtf = normalize_due(act.filters.get("date_to"))
        tasks = await crud.list_tasks(
            db,
            user_id=req.user_id,
            status=act.filters.get("status") if act.filters else None,
            date_from=dateparser.isoparse(df) if df else None,
            date_to=dateparser.isoparse(dtf) if dtf else None,
        )
        return {
            "mode": "tasks",
            "ok": True,
            "count": len(tasks),
            "tasks": [
                {
                    "id": x.id,
                    "titulo": x.titulo,
                    "status": x.status.value,
                    "data_limite": str(x.data_limite) if x.data_limite else None,
                }
                for x in tasks
            ],
        }

    elif act.action == "complete":
        if not act.task_id:
            return {
                "mode": "tasks",
                "ok": False,
                "message": "Preciso do task_id ou título para concluir.",
            }
        t = await crud.complete_task(db, act.task_id)
        if not t:
            return {"mode": "tasks", "ok": False, "message": "Task não encontrada."}
        return {
            "mode": "tasks",
            "ok": True,
            "message": f"Tarefa #{t.id} marcada como concluída.",
        }

    elif act.action == "update":
        if not act.task_id:
            return {
                "mode": "tasks",
                "ok": False,
                "message": "Preciso do task_id ou título para atualizar.",
            }

        field = act.update_field
        value = act.update_value

        # vê o estado atual
        t_current = await db.get(Task, act.task_id)
        if not t_current:
            return {"mode": "tasks", "ok": False, "message": "Task não encontrada."}

        # se está concluída → pede confirmação antes
        if t_current.status == StatusEnum.concluida:
            payload = {}
            if field:
                payload[field] = value
            CONFIRMATIONS[req.user_id] = {
                "type": "update",
                "task_id": act.task_id,
                "payload": payload,
            }
            return {
                "mode": "tasks",
                "ok": False,
                "needs_confirmation": True,
                "message": f"A atividade '{t_current.titulo}' está concluída. Quer realmente fazer esta alteração? (sim/não)",
            }

        # se não está concluída → atualiza diretamente
        if field == "data_limite":
            value = normalize_due(value)
        try:
            t = await crud.update_task(db, act.task_id, {field: value})
        except ValueError as e:
            return {"mode": "tasks", "ok": False, "message": str(e)}
        if not t:
            return {"mode": "tasks", "ok": False, "message": "Task não encontrada."}
        return {
            "mode": "tasks",
            "ok": True,
            "message": f"Tarefa #{t.id} atualizada.",
        }

    elif act.action == "delete":
        if not act.task_id:
            return {
                "mode": "tasks",
                "ok": False,
                "message": "Preciso do task_id ou título para excluir.",
            }

        t_current = await db.get(Task, act.task_id)
        if not t_current:
            return {"mode": "tasks", "ok": False, "message": "Task não encontrada."}

        # se está concluída → pede confirmação antes
        if t_current.status == StatusEnum.concluida:
            CONFIRMATIONS[req.user_id] = {
                "type": "delete",
                "task_id": act.task_id,
            }
            return {
                "mode": "tasks",
                "ok": False,
                "needs_confirmation": True,
                "message": f"A atividade '{t_current.titulo}' está concluída. Quer realmente apagá-la? (sim/não)",
            }

        # não concluída → apaga normal
        ok = await crud.delete_task(db, act.task_id)
        return {
            "mode": "tasks",
            "ok": ok,
            "message": "Excluída." if ok else "Task não encontrada.",
        }

    elif act.action == "plot":
        # Buscar todas as tarefas do utilizador
        tasks = await crud.list_tasks(db, user_id=req.user_id)

        text = msg_low  # já tínhamos msg_low no início do endpoint
        plot_kind = None
        b64 = None

        # 1) Gráfico pendentes vs concluídas (barras ou pizza)
        if "pendente" in text and ("concluíd" in text or "concluidas" in text or "concluídas" in text):
            if "circular" in text or "pizza" in text or "pie" in text:
                b64 = plot_status_pie(tasks)
                plot_kind = "status_pie"
            else:
                b64 = plot_status_bar(tasks)
                plot_kind = "status_bar"

        # 2) Gráfico por dia (pode ter dica de mês)
        elif "por dia" in text:
            # tenta apanhar "mês de novembro", etc. (super simples)
            month_map = {
                "janeiro": "01", "fevereiro": "02", "março": "03", "marco": "03",
                "abril": "04", "maio": "05", "junho": "06",
                "julho": "07", "agosto": "08", "setembro": "09",
                "outubro": "10", "novembro": "11", "dezembro": "12",
            }
            month_hint = None
            for nome, num in month_map.items():
                if nome in text:
                    # usa o ano atual
                    year = datetime.now().year
                    month_hint = f"{num}/{year}"
                    break

            b64 = plot_tasks_per_day(tasks, month_hint=month_hint)
            plot_kind = "tasks_per_day"

        # 3) Gráfico circular com nº de atividades por dia num mês específico
        elif "gráfico circular" in text or "gráfico de pizza" in text:
            # vamos interpretar como pie de status se não especificar mais nada
            b64 = plot_status_pie(tasks)
            plot_kind = "status_pie"

        # 4) Fallback: gráfico simples por status (barras)
        else:
            b64 = plot_status_bar(tasks)
            plot_kind = "status_bar"

        return {
            "mode": "tasks",
            "ok": True,
            "plot": "tasks",
            "plot_kind": plot_kind,
            "image_base64": b64,
            "message": "Aqui está o gráfico que pediste.",
        }

    # ---------- 5) PDF (RAG) se não for tarefa ----------
    if (not force_tasks) and req.collection:
        answer, cites = answer_query(
            req.message, user_id=req.user_id, collection=req.collection
        )
        return {
            "mode": "pdf",
            "ok": True,
            "answer": answer,
            "citations": [{"page": p, "snippet": s} for (s, p) in cites],
        }

    # ---------- 6) Fallback ----------
    return {
        "mode": "none",
        "ok": True,
        "message": "Não entendi como ação de tarefas e não há coleção ativa. Seleciona um PDF ou reformula o pedido.",
    }


# ---------- STARTUP ----------
@app.on_event("startup")
async def startup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


# ---------- TASKS ----------
@app.post("/tasks", response_model=TaskOut)
async def create_task(
    payload: TaskCreate,
    db: AsyncSession = Depends(get_session),
):
    try:
        data_norm = normalize_due(payload.data_limite) if payload.data_limite else None
        prio = int(payload.prioridade) if payload.prioridade is not None else 2
        task = await crud.create_task(
            db=db,
            user_id=payload.user_id,
            titulo=payload.titulo,
            descricao=payload.descricao or "",
            prioridade=prio,
            data_limite=data_norm,
        )
        return task
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        print("ERROR /tasks:", repr(e))
        raise HTTPException(status_code=500, detail="Falha ao criar tarefa")


@app.get("/tasks", response_model=list[TaskOut])
async def list_tasks(
    user_id: str = "demo",
    status: str | None = None,
    db: AsyncSession = Depends(get_session),
):
    tasks = await crud.list_tasks(db, user_id=user_id, status=status)
    return tasks


@app.patch("/tasks/{task_id}", response_model=TaskOut)
async def patch_task(
    task_id: int,
    payload: TaskUpdate,
    db: AsyncSession = Depends(get_session),
):
    try:
        updates = {
            k: v
            for k, v in payload.model_dump(exclude_unset=True).items()
            if v is not None
        }
        task = await crud.update_task(db, task_id, updates)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not task:
        raise HTTPException(404, "Task não encontrada")
    return task


@app.post("/tasks/{task_id}/complete", response_model=TaskOut)
async def complete_task(
    task_id: int,
    db: AsyncSession = Depends(get_session),
):
    task = await crud.complete_task(db, task_id)
    if not task:
        raise HTTPException(404, "Task não encontrada")
    return task


@app.delete("/tasks/{task_id}")
async def remove_task(
    task_id: int,
    db: AsyncSession = Depends(get_session),
):
    ok = await crud.delete_task(db, task_id)
    if not ok:
        raise HTTPException(404, "Task não encontrada")
    return {"ok": True}


@app.get("/tasks/plots/status.png")
async def tasks_status_plot(
    user_id: str = "demo",
    db: AsyncSession = Depends(get_session),
):
    tasks = await crud.list_tasks(db, user_id)
    b64 = plot_status(tasks)
    return {"image_base64": b64}


# ---------- CONVERSAS ----------
@app.post("/conversations", response_model=ConversationOut)
async def create_conversation(
    payload: ConversationCreate,
    db: AsyncSession = Depends(get_session),
):
    return await crud.create_conversation(db, payload.user_id, payload.titulo)


@app.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(
    user_id: str = "demo",
    db: AsyncSession = Depends(get_session),
):
    return await crud.list_conversations(db, user_id)


@app.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
async def get_messages(
    conversation_id: int,
    db: AsyncSession = Depends(get_session),
):
    return await crud.get_messages(db, conversation_id)


@app.post("/conversations/{conversation_id}/messages", response_model=MessageOut)
async def add_message(
    conversation_id: int,
    payload: MessageCreate,
    db: AsyncSession = Depends(get_session),
):
    return await crud.add_message(db, conversation_id, payload.role, payload.content)


# ---------- PDF RAG: COLEÇÕES ----------
@app.get("/pdf/collections")
async def pdf_collections(user_id: str = "demo"):
    return {"collections": list_collections(user_id)}


@app.post("/pdf/upload")
async def upload_pdf(
    user_id: str = Query("demo"),
    collection: str = Query(..., description="nome da coleção/documento"),
    file: UploadFile = File(...),
):
    data = await file.read()
    tmp_path = f"./uploads_{user_id}_{collection}.pdf"
    with open(tmp_path, "wb") as f:
        f.write(data)
    n_chunks = build_index_from_pdf(
        tmp_path,
        user_id=user_id,
        collection=collection,
        original_filename=file.filename,
    )
    return {"ok": True, "indexed_chunks": n_chunks, "collection": collection}


@app.post("/pdf/ask")
async def ask_pdf(payload: PDFChatRequest):
    answer, cites = answer_query(
        payload.question, user_id=payload.user_id, collection=payload.collection
    )
    return {
        "ok": True,
        "answer": answer,
        "citations": [{"page": p, "snippet": s} for (s, p) in cites],
    }


@app.delete("/pdf/collections/{collection}")
async def remove_pdf_collection(
    collection: str,
    user_id: str = Query("demo"),
):
    ok = delete_collection(user_id, collection)
    return {"ok": ok}


@app.patch("/pdf/collections/rename")
async def rename_pdf_collection(req: RenameReq):
    ok = rename_collection(req.user_id, req.old, req.new)
    return {"ok": ok}

