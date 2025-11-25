# backend/pdf_qa.py
import os, json, shutil, time
from typing import Optional, Tuple, List, Dict
from langchain_community.document_loaders import PyPDFLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import FAISS
from langchain_google_genai import GoogleGenerativeAIEmbeddings, ChatGoogleGenerativeAI

# ===== Config =====
CHUNK_SIZE = 1200
CHUNK_OVERLAP = 150
INDEX_DIR = os.getenv("INDEX_DIR", "./faiss_indexes")  # raiz dos índices

# cache em memória: {(user_id, collection): FAISS}
INDEXES: dict[tuple[str,str], FAISS] = {}

# ===== Helpers =====
def _emb() -> GoogleGenerativeAIEmbeddings:
    return GoogleGenerativeAIEmbeddings(
        model="models/text-embedding-004",
        google_api_key=os.getenv("GEMINI_API_KEY")
    )

def _llm():
    return ChatGoogleGenerativeAI(
        model=os.getenv("MODEL_NAME", "gemini-2.5-flash"),
        api_key=os.getenv("GEMINI_API_KEY")
    )

def _coll_path(user_id: str, collection: str) -> str:
    return os.path.join(INDEX_DIR, user_id, collection)

def _meta_path(user_id: str, collection: str) -> str:
    return os.path.join(_coll_path(user_id, collection), "meta.json")

def _ensure_dir(path: str):
    os.makedirs(path, exist_ok=True)

def _save_meta(user_id: str, collection: str, meta: Dict):
    _ensure_dir(_coll_path(user_id, collection))
    with open(_meta_path(user_id, collection), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

def _load_meta(user_id: str, collection: str) -> Dict:
    try:
        with open(_meta_path(user_id, collection), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

# ===== Persistência do FAISS =====
def save_index(user_id: str, collection: str) -> None:
    key = (user_id, collection)
    if key not in INDEXES:
        return
    path = _coll_path(user_id, collection)
    _ensure_dir(path)
    INDEXES[key].save_local(path)

def load_index(user_id: str, collection: str) -> bool:
    path = _coll_path(user_id, collection)
    if not os.path.isdir(path):
        return False
    vs = FAISS.load_local(path, _emb(), allow_dangerous_deserialization=True)
    INDEXES[(user_id, collection)] = vs
    return True

def has_index(user_id: str, collection: str) -> bool:
    return (user_id, collection) in INDEXES or os.path.isdir(_coll_path(user_id, collection))

# ===== CRUD de coleções =====
def list_collections(user_id: str) -> List[Dict]:
    root = os.path.join(INDEX_DIR, user_id)
    if not os.path.isdir(root):
        return []
    cols = []
    for name in sorted(os.listdir(root)):
        cpath = os.path.join(root, name)
        if not os.path.isdir(cpath): 
            continue
        meta = _load_meta(user_id, name)
        cols.append({
            "collection": name,
            "filename": meta.get("filename"),
            "created_at": meta.get("created_at"),
            "chunks": meta.get("chunks"),
        })
    return cols

def delete_collection(user_id: str, collection: str) -> bool:
    path = _coll_path(user_id, collection)
    if not os.path.isdir(path):
        return False
    shutil.rmtree(path, ignore_errors=True)
    INDEXES.pop((user_id, collection), None)
    return True

def rename_collection(user_id: str, old: str, new: str) -> bool:
    oldp = _coll_path(user_id, old)
    newp = _coll_path(user_id, new)
    if not os.path.isdir(oldp):
        return False
    if os.path.exists(newp):
        raise FileExistsError("Já existe uma coleção com esse nome.")
    os.makedirs(os.path.dirname(newp), exist_ok=True)
    os.rename(oldp, newp)
    if (user_id, old) in INDEXES:
        INDEXES[(user_id, new)] = INDEXES.pop((user_id, old))
    return True

# ===== Construção + QA =====
def build_index_from_pdf(pdf_path: str, user_id: str, collection: str, original_filename: str) -> int:
    """Cria índice FAISS para a coleção (um PDF por coleção)."""
    loader = PyPDFLoader(pdf_path)
    docs = loader.load()
    splitter = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
    chunks = splitter.split_documents(docs)
    vs = FAISS.from_documents(chunks, _emb())
    INDEXES[(user_id, collection)] = vs
    save_index(user_id, collection)
    _save_meta(user_id, collection, {
        "filename": original_filename,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "chunks": len(chunks),
    })
    return len(chunks)

def answer_query(question: str, user_id: str, collection: str, k: int = 4) -> Tuple[str, List[Tuple[str,int]]]:
    """RAG sobre a coleção específica."""
    if not has_index(user_id, collection):
        return "Não encontrei essa coleção. Faz upload primeiro ou escolhe outra.", []
    if (user_id, collection) not in INDEXES:
        ok = load_index(user_id, collection)
        if not ok:
            return "Falha ao carregar índice FAISS da coleção.", []
    vs = INDEXES[(user_id, collection)]
    docs = vs.similarity_search(question, k=k)
    context = "\n\n".join([f"(p.{d.metadata.get('page',0)+1}) {d.page_content}" for d in docs])

    llm = _llm()
    prompt = f"""Usa APENAS a informação do CONTEXTO para responder de forma concisa.
Se não encontrares a resposta no contexto, diz explicitamente que não está no PDF.

PERGUNTA:
{question}

CONTEXTO:
{context}
"""
    resp = llm.invoke(prompt)
    cites = []
    for d in docs:
        snippet = d.page_content[:120] + ("…" if len(d.page_content) > 120 else "")
        cites.append((snippet, d.metadata.get("page",0)+1))
    return resp.content.strip(), cites
