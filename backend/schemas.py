from pydantic import BaseModel
from datetime import datetime
from typing import Optional, Literal

class TaskCreate(BaseModel):
    user_id: str = "demo"
    titulo: str
    descricao: str = ""
    prioridade: int = 2
    data_limite: Optional[datetime] = None

class TaskUpdate(BaseModel):
    titulo: Optional[str] = None
    descricao: Optional[str] = None
    prioridade: Optional[int] = None
    data_limite: Optional[datetime] = None
    status: Optional[Literal["pendente","em_progresso","concluida"]] = None

class TaskOut(BaseModel):
    id: int
    user_id: str
    titulo: str
    descricao: str
    prioridade: int
    status: str
    data_limite: Optional[datetime] = None
    criado_em: datetime
    atualizado_em: datetime
    concluido_em: Optional[datetime] = None
    class Config:
        from_attributes = True

class ConversationCreate(BaseModel):
    user_id: str = "demo"
    titulo: str = "Nova conversa"

class ConversationOut(BaseModel):
    id: int
    user_id: str
    titulo: str
    criado_em: datetime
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
    created_at: datetime
    class Config:
        from_attributes = True
