from pathlib import Path
import secrets

root = Path(__file__).resolve().parent
env = root / ".env"
if not env.exists():
    config = (root / ".env.example").read_text()
    for key in ("POSTGRES_PASSWORD", "JWT_SECRET_KEY"):
        config = config.replace(key+"=", key+"="+secrets.token_hex(32), 1)
    with env.open("x", encoding="utf8") as file:
        file.write(config)
    print("Created private local .env")
else:
    print("Keeping existing .env")
