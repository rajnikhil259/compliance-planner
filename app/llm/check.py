"""Send one tiny request to every configured model:  python -m app.llm.check"""
import asyncio

import httpx
from dotenv import load_dotenv

from app.llm.client import complete
from app.llm.config import load_models


async def main():
    load_dotenv()
    async with httpx.AsyncClient() as http:
        for model in load_models().values():
            try:
                reply = await complete(http, model, "You answer briefly.", "Say OK.", 200)
                cost = model.cost(reply.input_tokens, reply.output_tokens)
                print(f"PASS {model.id}: {reply.text.strip()[:40]!r} "
                      f"tokens={reply.input_tokens}+{reply.output_tokens} cost=${cost:.6f}")
            except Exception as error:  # report every model, even if one fails
                print(f"FAIL {model.id}: {error}")


if __name__ == "__main__":
    asyncio.run(main())
