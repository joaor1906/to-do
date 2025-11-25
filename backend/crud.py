from datetime import datetime
from difflib import get_close_matches
from dateutil import parser as dateparser
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from .models import Task, StatusEnum, Conversation, Message


# ===============================
#     CRIAR TAREFA
# ===============================
async def create_task(db: AsyncSession, user_id: str, titulo: str, descricao: str,
                      prioridade: int, data_limite):
    # prioridade normalizada 1..3
    try:
        prioridade = int(prioridade)
    except Exception:
        prioridade = 2
    prioridade = max(1, min(3, prioridade))

    # converter data
    dt = None
    if isinstance(data_limite, str) and data_limite.strip():
        try:
            dt = dateparser.isoparse(data_limite)
        except Exception:
            dt = None
    elif isinstance(data_limite, datetime):
        dt = data_limite

    t = Task(
        user_id=user_id,
        titulo=titulo,
        descricao=descricao or "",
        prioridade=prioridade,
        status=StatusEnum.pendente,
        data_limite=dt,
    )
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return t


# ===============================
#     LISTAR TAREFAS
# ===============================
async def list_tasks(
    db: AsyncSession,
    user_id: str,
    status: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
):
    stmt = select(Task).where(Task.user_id == user_id)

    if status:
        aliases = {
            "todo": "pendente",
            "in_progress": "em_progresso",
            "done": "concluida",
        }
        status_norm = aliases.get(status, status)
        stmt = stmt.where(Task.status == StatusEnum(status_norm))

    if date_from:
        stmt = stmt.where(Task.data_limite >= date_from)
    if date_to:
        stmt = stmt.where(Task.data_limite < date_to)

    stmt = stmt.order_by(Task.data_limite.is_(None), Task.data_limite)

    res = (await db.execute(stmt)).scalars().all()
    return res


# ===============================
#     EDITAR TAREFA
# ===============================
async def update_task(db: AsyncSession, task_id: int, payload: dict):
    t = await db.get(Task, task_id)
    if not t:
        return None

    # ⚠️ PERMITIMOS editar concluídas — a confirmação é feita no /assistant
    for k, v in payload.items():
        if v is not None:
            setattr(t, k, v)

    await db.commit()
    await db.refresh(t)
    return t


# ===============================
#     MARCAR COMO CONCLUÍDA
# ===============================
async def complete_task(db: AsyncSession, task_id: int):
    t = await db.get(Task, task_id)
    if not t:
        return None

    if t.status != StatusEnum.concluida:
        t.status = StatusEnum.concluida
        t.concluido_em = datetime.utcnow()
        await db.commit()
        await db.refresh(t)

    return t


# ===============================
#     APAGAR TAREFA
# ===============================
async def delete_task(db: AsyncSession, task_id: int):
    t = await db.get(Task, task_id)
    if not t:
        return False

    # ⚠️ NÃO bloquear apagar concluída
    # confirmação é dada pelo /assistant
    await db.delete(t)
    await db.commit()
    return True


# ===============================
#     CONVERSAS
# ===============================
async def create_conversation(db: AsyncSession, user_id: str, titulo: str):
    c = Conversation(user_id=user_id, titulo=titulo)
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return c


async def list_conversations(db: AsyncSession, user_id: str):
    res = (
        await db.execute(
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.criado_em.desc())
        )
    ).scalars().all()
    return res


async def add_message(db: AsyncSession, conversation_id: int, role: str, content: str):
    m = Message(conversation_id=conversation_id, role=role, content=content)
    db.add(m)
    await db.commit()
    await db.refresh(m)
    return m


async def get_messages(db: AsyncSession, conversation_id: int):
    res = (
        await db.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at)
        )
    ).scalars().all()
    return res


# ===============================
#     PROCURAR TAREFA POR TÍTULO
# ===============================
async def find_task_by_title(db: AsyncSession, user_id: str, title: str):
    q = select(Task).where(Task.user_id == user_id)
    tasks = (await db.execute(q)).scalars().all()
    if not tasks:
        return None

    title_norm = title.strip().lower()

    # match exato
    exact = [t for t in tasks if t.titulo.strip().lower() == title_norm]
    if exact:
        return exact[0]

    # contains
    contains = [t for t in tasks if title_norm in t.titulo.strip().lower()]
    if len(contains) == 1:
        return contains[0]

    # aproximação
    titles = [t.titulo for t in tasks]
    best = get_close_matches(title, titles, n=1, cutoff=0.6)
    if best:
        for t in tasks:
            if t.titulo == best[0]:
                return t

    return None
