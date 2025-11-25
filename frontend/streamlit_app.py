# frontend/streamlit_app.py
import os
import base64
import requests
import pandas as pd
from datetime import datetime
import streamlit as st

API = os.getenv("API_BASE", "http://localhost:8000")

st.set_page_config(page_title="Assistente", layout="wide")

# ---------- Fundo cinza claro ----------
st.markdown(
    """
<style>
[data-testid="stAppViewContainer"] {
    background-color: #f3f4f6;
}
</style>
""",
    unsafe_allow_html=True,
)

# ------------------ Helpers ------------------
def refresh_collections():
    try:
        r = requests.get(f"{API}/pdf/collections", params={"user_id": "demo"})
        return r.json().get("collections", []) if r.ok else []
    except Exception:
        return []


def upload_collection(coll_name: str, file):
    return requests.post(
        f"{API}/pdf/upload",
        params={"user_id": "demo", "collection": coll_name},
        files={"file": (file.name, file.getvalue(), "application/pdf")},
    )


# ---------- Estado ----------
if "active_collection" not in st.session_state:
    # começa em pedidos de tarefas
    st.session_state.active_collection = "__TASKS__"

if "chat_histories" not in st.session_state:
    # chave: "__TASKS__", nome da coleção ou "__NEW__"
    st.session_state.chat_histories = {}

# Layout: 3 colunas — esquerda: biblioteca, centro: chat, direita: tarefas
sidebar_left, main, sidebar_right = st.columns([1.0, 1.6, 1.6], gap="large")


def get_chat_key():
    ac = st.session_state.active_collection
    if ac is None:
        return "__NEW__"
    return ac


# ============== SIDEBAR ESQUERDA: Biblioteca de documentos ==============
with sidebar_left:
    st.subheader("📚 Biblioteca")

    collections = refresh_collections()
    names = [c["collection"] for c in collections]
    TASKS_ENTRY = "Pedidos de Tarefas"

    # Botão fixo "Nova conversa"
    if st.button("➕ Nova conversa"):
        st.session_state.active_collection = None
        st.session_state.chat_histories["__NEW__"] = []

    # Se NÃO estamos em "nova conversa", mostra o rádio
    if st.session_state.active_collection is not None:
        display_names = [TASKS_ENTRY] + names

        if display_names:
            current_label = (
                TASKS_ENTRY
                if st.session_state.active_collection == "__TASKS__"
                else st.session_state.active_collection
            )
            default_idx = (
                display_names.index(current_label)
                if current_label in display_names
                else 0
            )

            chosen_label = st.radio(
                "Conversas",
                display_names,
                index=default_idx,
                label_visibility="collapsed",
            )

            st.session_state.active_collection = (
                "__TASKS__" if chosen_label == TASKS_ENTRY else chosen_label
            )
        else:
            st.info("Sem conversas de PDF. Use 'Nova conversa' e faça upload.")
            st.session_state.active_collection = "__TASKS__"
    else:
        st.caption("🆕 Nova conversa PDF: escolha um nome e faça upload no centro.")

    # Metadados / ajuda
    ac = st.session_state.active_collection
    if ac == "__TASKS__":  # modo tarefas
        st.caption(
            "🎯 **Pedidos de Tarefas**: use o chat para criar, listar, adiar, concluir ou excluir tarefas."
        )
    elif ac is None:
        st.caption("Conversa em branco. Depois do upload, surgirá na lista.")
    else:
        meta = next((c for c in collections if c["collection"] == ac), None)
        if meta:
            st.caption(f"**Ficheiro:** {meta.get('filename', '(desconhecido)')}")
            st.caption(
                f"**Chunks:** {meta.get('chunks','?')}  •  **Criado:** {meta.get('created_at','-')}"
            )

    # Ações renomear/excluir (apenas para conversas de PDF reais)
    c1, c2, c3 = st.columns([1, 1, 1])
    with c1:
        if st.button("🔄", help="Atualizar lista"):
            collections = refresh_collections()
    with c2:
        if ac not in (None, "__TASKS__"):
            with st.popover("✏️", use_container_width=True):
                newname = st.text_input("Novo nome", value=ac)
                if st.button("Guardar"):
                    rr = requests.patch(
                        f"{API}/pdf/collections/rename",
                        json={"user_id": "demo", "old": ac, "new": newname},
                    )
                    if rr.ok and rr.json().get("ok"):
                        st.success("Renomeada.")
                        st.session_state.active_collection = newname
                    else:
                        st.error("Falha a renomear.")
    with c3:
        if ac not in (None, "__TASKS__") and st.button(
            "🗑️", help="Eliminar conversa/PDF"
        ):
            rr = requests.delete(
                f"{API}/pdf/collections/{ac}", params={"user_id": "demo"}
            )
            if rr.ok and rr.json().get("ok"):
                st.success("Conversa/PDF excluído.")
                st.session_state.active_collection = "__TASKS__"
                st.session_state.chat_histories.pop(ac, None)
            else:
                st.error("Falha ao excluir.")


# ============== ÁREA CENTRAL: Chat unificado ==============
with main:
    st.subheader("🤖 Assistente")

    ac = st.session_state.active_collection
    if ac == "__TASKS__":
        mode_label = "Pedidos de Tarefas"
    elif ac is None:
        mode_label = "Nova conversa PDF"
    else:
        mode_label = f"PDF → {ac}"
    st.caption(f"Modo: {mode_label}")

    key = get_chat_key()
    if key not in st.session_state.chat_histories:
        st.session_state.chat_histories[key] = []
    msgs = st.session_state.chat_histories[key]

    # histórico
    for m in msgs:
        with st.chat_message(m["role"]):
            # texto
            if m.get("content"):
                st.write(m["content"])
            # imagem de gráfico, se existir
            if m.get("image_base64"):
                st.image(base64.b64decode(m["image_base64"]))

    # ===================== INPUT DE CHAT =====================
    q = st.chat_input("Escreva aqui… (tarefas ou perguntas ao PDF)")
    if q:
        msgs.append({"role": "user", "content": q})
        try:
            collection_for_backend = None if ac in (None, "__TASKS__") else ac

            rr = requests.post(
                f"{API}/assistant",
                json={
                    "user_id": "demo",
                    "message": q,
                    "collection": collection_for_backend,
                },
            )
            if rr.ok:
                data = rr.json()

                # tarefas — listagem (se o backend devolver tasks)
                if data.get("mode") == "tasks" and data.get("tasks"):
                    df = pd.DataFrame(data["tasks"])
                    st.dataframe(df, use_container_width=True, hide_index=True)

                # construir mensagem do assistente
                assistant_msg = {
                    "role": "assistant",
                    "content": data.get("message", ""),
                }

                # se vier um gráfico em base64, associa à mensagem
                if data.get("image_base64"):
                    assistant_msg["image_base64"] = data["image_base64"]

                # pdf — resposta + citações
                if data.get("mode") == "pdf":
                    # sobrescrevemos content com a resposta textual do PDF
                    assistant_msg["content"] = data.get("answer", "(sem resposta)")

                msgs.append(assistant_msg)

                # mostrar citações (para PDF) fora da bolha
                if data.get("mode") == "pdf":
                    for c in data.get("citations", []):
                        st.caption(f"(p.{c['page']}) {c['snippet']}")
            else:
                st.error(rr.text)
        except Exception as e:
            st.error(str(e))

        st.session_state.chat_histories[key] = msgs
        st.rerun()

    st.markdown("---")

    # Upload PDF (só quando NÃO for "__TASKS__")
    st.markdown("**Adicionar/Atualizar documento PDF**")
    u1, u2 = st.columns([2, 1])
    with u1:
        disabled_upload = ac == "__TASKS__"
        pdf_file = st.file_uploader(
            "PDF", type=["pdf"], key="pdf_upload_center", disabled=disabled_upload
        )
        default_name = "" if ac in ("__TASKS__", None) else ac
        coll_name = st.text_input(
            "Nome da coleção (conversa PDF)",
            value=default_name,
            disabled=disabled_upload,
        )
    with u2:
        if st.button("📥 Enviar PDF", disabled=disabled_upload):
            if pdf_file and coll_name:
                with st.spinner("A indexar..."):
                    rr = upload_collection(coll_name, pdf_file)
                if rr.ok and rr.json().get("ok"):
                    st.success(
                        f"Conversa/PDF '{coll_name}' pronta ({rr.json().get('indexed_chunks')} chunks)."
                    )
                    st.session_state.active_collection = coll_name
                    st.session_state.chat_histories[coll_name] = []
                    st.rerun()
                else:
                    st.error(rr.text if not rr.ok else rr.json())
            else:
                st.warning("Escolha um PDF e um nome de coleção.")


# ============== SIDEBAR DIREITA: Tarefas ==============
with sidebar_right:
    st.subheader("📌 Tarefas")

    # --- Criar nova tarefa ---
    with st.form("nova"):
        titulo = st.text_input("Título")
        descricao = st.text_area("Descrição", height=70)
        prioridade = st.select_slider(
            "Prioridade (1 baixa - 3 alta)", options=[1, 2, 3], value=2
        )
        data = st.date_input("Data limite", value=None)
        hora = st.time_input("Hora limite", value=None)
        submitted = st.form_submit_button("➕ Adicionar")
        if submitted and titulo:
            data_limite = None
            if data:
                hora_str = hora.strftime("%H:%M:%S") if hora is not None else "09:00:00"
                data_limite = f"{data}T{hora_str}"
            r = requests.post(
                f"{API}/tasks",
                json={
                    "titulo": titulo,
                    "descricao": descricao,
                    "prioridade": int(prioridade),
                    "data_limite": data_limite,
                },
            )
            st.success("OK" if r.ok else r.text)

    # --- Lista de tarefas com filtro por mês + edição inline + ícones ---
    r = requests.get(f"{API}/tasks")
    if r.ok:
        tasks = pd.DataFrame(r.json())
        if not tasks.empty:
            st.markdown("### Lista de tarefas")

            df = tasks.copy()
            df["data_limite"] = pd.to_datetime(df["data_limite"], errors="coerce")

            # colunas auxiliares
            df["data_date"] = df["data_limite"].dt.date
            df["data_time"] = df["data_limite"].dt.time

            # FILTRO POR MÊS
            valid_dates = df["data_limite"].dropna()
            if not valid_dates.empty:
                df["year_month"] = df["data_limite"].dt.to_period("M")

                months = sorted(df["year_month"].unique())
                month_label_map = {m: f"{m.month:02d}/{m.year}" for m in months}

                options_labels = ["Todos os meses"] + [
                    month_label_map[m] for m in months
                ]

                selected_label = st.selectbox(
                    "Ver tarefas de:",
                    options_labels,
                    index=0,
                )

                if selected_label != "Todos os meses":
                    sel_period = None
                    for p, lab in month_label_map.items():
                        if lab == selected_label:
                            sel_period = p
                            break
                    if sel_period is not None:
                        df = df[df["year_month"] == sel_period]
            else:
                st.info(
                    "Sem datas definidas nas tarefas. A mostrar todas sem filtro de mês."
                )

            if df.empty:
                st.info("Sem tarefas para o mês selecionado.")
            else:
                df = df.sort_values(
                    by=["data_date", "data_time"],
                    ascending=[True, True],
                    na_position="last",
                )

                for _, row in df.iterrows():
                    task_id = int(row["id"])
                    deadline = row["data_limite"]

                    if pd.isna(deadline):
                        date_val = None
                        time_val = None
                    else:
                        if not isinstance(deadline, datetime):
                            deadline = pd.to_datetime(deadline)
                        date_val = deadline.date()
                        time_val = deadline.time()

                    status = row["status"]
                    status_icon = "✅" if status == "concluida" else "🕒"

                    c1, c2, c3, c4, c5, c6, c7, c8 = st.columns(
                        [0.8, 3.0, 2.3, 2.3, 0.3, 0.3, 0.9, 0.9]
                    )

                    # ID
                    c1.markdown(f"**#{task_id}**")

                    # título editável
                    new_title = c2.text_input(
                        "Título",
                        value=row["titulo"],
                        key=f"title_{task_id}",
                        label_visibility="collapsed",
                    )

                    # data e hora editáveis
                    new_date = c3.date_input(
                        "Data",
                        value=date_val,
                        key=f"date_{task_id}",
                        label_visibility="collapsed",
                    )
                    new_time = c4.time_input(
                        "Hora",
                        value=time_val
                        if time_val
                        else datetime.strptime("09:00", "%H:%M").time(),
                        key=f"time_{task_id}",
                        label_visibility="collapsed",
                    )

                    # status (ícone)
                    c5.write(status_icon)
                    c6.write("")  # espaçador

                    # botão para alternar status pendente/concluída
                    toggle_label = "↩️" if status == "concluida" else "✅"
                    if c7.button(toggle_label, key=f"toggle_{task_id}"):
                        new_status = "pendente" if status == "concluida" else "concluida"
                        if new_status == "pendente":
                            rr = requests.patch(
                                f"{API}/tasks/{task_id}",
                                json={"status": new_status},
                            )
                        else:
                            rr = requests.post(f"{API}/tasks/{task_id}/complete")
                        if rr.ok:
                            st.rerun()
                        else:
                            st.error(rr.text)

                    # eliminar
                    if c8.button("🗑️", key=f"del_{task_id}"):
                        rr = requests.delete(f"{API}/tasks/{task_id}")
                        if rr.ok:
                            st.rerun()
                        else:
                            st.error(rr.text)
        else:
            st.info("Sem tarefas.")
