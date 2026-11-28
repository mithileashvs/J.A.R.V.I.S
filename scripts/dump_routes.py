import os
import sys

sys.path.insert(0, os.path.abspath("."))
from app.main import app

def dump():
    routes = []
    for r in app.routes:
        if hasattr(r, "path"):
            methods = sorted(list(r.methods)) if hasattr(r, "methods") else ["WS"]
            routes.append(f"{methods} {r.path}")
        elif hasattr(r, "original_router"):
            for sub_r in r.original_router.routes:
                methods = sorted(list(sub_r.methods)) if hasattr(sub_r, "methods") else ["WS"]
                routes.append(f"{methods} {sub_r.path}")
    routes.sort()
    output_path = sys.argv[1] if len(sys.argv) > 1 else "docs/phase3/routes_before.txt"
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(routes) + "\n")
    print(f"Dumped {len(routes)} routes to {output_path}")

if __name__ == "__main__":
    dump()
