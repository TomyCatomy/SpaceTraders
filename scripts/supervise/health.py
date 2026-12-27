"""Whether HQ answers, and one that stopped answering."""
import httpx

GRACE = 300.0  # HQ resumes every actor before it serves
FAILURES = 4


async def answers(url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=20, trust_env=False) as http:
            return (await http.get(f"{url}/health")).is_success
    except httpx.HTTPError:
        return False
