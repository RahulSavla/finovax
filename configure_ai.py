"""Interactive local setup. Never put keys in command arguments."""
import getpass
import os
import runpy
from pathlib import Path
from dotenv import dotenv_values, set_key

root = Path(__file__).resolve().parent
runpy.run_path(str(root / "configure.py"))
env = root / ".env"
values = dotenv_values(env)
for name, key, model in [("Gemini", "GOOGLE_API_KEY", "LLM_MODEL"),
                         ("OpenRouter", "OPENROUTER_API_KEY", "OPENROUTER_MODEL")]:
    secret = getpass.getpass(f"{name} key (hidden, Enter to keep or skip): ").strip()
    if secret:
        set_key(str(env), key, secret)
    if secret or values.get(key):
        choice = input(f"{name} model ID (Enter to keep): ").strip()
        if choice:
            set_key(str(env), model, choice)
values = dotenv_values(env)
while True:
    provider = input("Active provider (google / openrouter / local): ").strip().lower()
    if provider == "local" or (provider == "google" and values.get("GOOGLE_API_KEY") and values.get("LLM_MODEL")) or (
            provider == "openrouter" and values.get("OPENROUTER_API_KEY") and values.get("OPENROUTER_MODEL")):
        break
    print("Choose a provider with a key and model ID, or local.")
set_key(str(env), "LLM_PROVIDER", provider)
print("Saved. Restart the server to use", provider)
