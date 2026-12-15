"""Optional live smoke test; disabled unless explicitly enabled."""
import asyncio, os, pytest
from app.core.config import get_settings
from app.services.openai_service import OpenAIChatService

@pytest.mark.skipif(os.getenv("RUN_OPENAI_INTEGRATION") != "1" or not os.getenv("OPENAI_API_KEY"), reason="Requiere RUN_OPENAI_INTEGRATION=1 y OPENAI_API_KEY")
def test_openai_live_chat_smoke():
    async def run():
        service = OpenAIChatService(get_settings())
        try:
            assert (await service.generate_answer("Respondé únicamente: conexión correcta")).strip()
        finally:
            await service.client.close()
    asyncio.run(run())
