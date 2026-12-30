"""OpenRouter adapter for the two asynchronous interfaces used by FinovaX."""
from dataclasses import dataclass, field, replace

import httpx
from langchain_core.messages import AIMessage
from pydantic import BaseModel


@dataclass(frozen=True)
class OpenRouter:
    key: str = field(repr=False)
    model: str
    schema: type[BaseModel] | None = None

    def with_structured_output(self, schema):
        return replace(self, schema=schema)

    async def ainvoke(self, prompt):
        roles = {"human": "user", "system": "system", "ai": "assistant"}
        messages = ([{"role": "user", "content": prompt}] if isinstance(prompt, str)
                    else [{"role": roles[m.type], "content": m.content} for m in prompt])
        body = dict(model=self.model, messages=messages, temperature=0.1, max_tokens=4096)
        if self.schema:
            body["provider"] = {"require_parameters": True}
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": self.schema.__name__, "strict": False,
                                "schema": self.schema.model_json_schema()},
            }
        async with httpx.AsyncClient(timeout=180) as client:
            response = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": "Bearer " + self.key}, json=body,
            )
        if not response.is_success:
            raise RuntimeError(f"OpenRouter HTTP {response.status_code}")
        choices = response.json().get("choices") or []
        text = choices[0]["message"].get("content") if choices else None
        if not isinstance(text, str) or not text.strip():
            raise RuntimeError("OpenRouter returned no text")
        return self.schema.model_validate_json(text) if self.schema else AIMessage(content=text)
