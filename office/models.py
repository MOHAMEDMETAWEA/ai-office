"""python -m office.models  — lists CURRENTLY free OpenRouter models that advertise tool support (no API key needed)."""
from . import config
from .llm import free_tool_models

def main():
    ids = free_tool_models(config.OPENAI_BASE_URL)
    if not ids: print("No free tool-capable models found right now."); return
    print(f"{len(ids)} free models with tool support (best guess first). Set one with: export LLM_MODEL=<id>\n")
    for i in ids[:20]: print(" ", i)
    print("\nTip: LLM_MODEL=auto-free picks and falls back among these automatically. Verify with: python -m office.doctor")

if __name__ == "__main__": main()
