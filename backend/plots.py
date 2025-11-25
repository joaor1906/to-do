import io, base64
import matplotlib.pyplot as plt
from collections import Counter

def plot_status(tasks):
    counts = Counter([t.status.value for t in tasks])
    fig, ax = plt.subplots()
    ax.bar(list(counts.keys()), list(counts.values()))
    ax.set_title("Tarefas por status")
    ax.set_ylabel("Quantidade")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()
