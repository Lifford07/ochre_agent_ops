"""Print the compiled LangGraph Mermaid diagram and save it to disk."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.graph import ochre_ops_graph  # noqa: E402


def main() -> None:
    mermaid = ochre_ops_graph.get_graph().draw_mermaid()
    print(mermaid)
    output_path = REPO_ROOT / "graph_architecture.mmd"
    output_path.write_text(mermaid + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
