from sqlalchemy import String, Enum, Text, DateTime, func, Integer, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base
import enum

class StatusEnum(str, enum.Enum):
    pendente = "pendente"
    em_progresso = "em_progresso"
    concluida = "concluida"

class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    titulo: Mapped[str] = mapped_column(String(200), index=True)
    descricao: Mapped[str] = mapped_column(Text, default="")
    prioridade: Mapped[int] = mapped_column(Integer, default=2)
    status: Mapped[StatusEnum] = mapped_column(Enum(StatusEnum), default=StatusEnum.pendente, index=True)
    data_limite: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    criado_em: Mapped[DateTime] = mapped_column(DateTime, server_default=func.now())
    atualizado_em: Mapped[DateTime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    concluido_em: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)

class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    titulo: Mapped[str] = mapped_column(String(200), default="Nova conversa")
    criado_em: Mapped[DateTime] = mapped_column(DateTime, server_default=func.now())

class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[DateTime] = mapped_column(DateTime, server_default=func.now())
