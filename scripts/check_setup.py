"""Check your environment: python scripts/check_setup.py"""
import asyncio, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.ai.service import get_provider  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.crawler.browser import BrowserSession, browser_support  # noqa: E402
from app.services.pdf_export import reportlab_available  # noqa: E402


async def main():
    s = get_settings()
    print(f"Python {sys.version.split()[0]} {'OK' if sys.version_info >= (3, 11) else '-> need 3.11+'}")
    ok, why = browser_support()
    if ok and s.use_browser:
        async with BrowserSession(s) as b:
            print("Browser analysis:", "OK" if b.available else f"unavailable - {b.unavailable_reason}")
    else:
        print("Browser analysis:", "disabled" if ok else f"unavailable - {why}")
    print("PDF export:", "OK" if reportlab_available() else "unavailable (pip install reportlab)")
    p = get_provider(s)
    if p is None:
        print("AI: disabled (AI_PROVIDER=none)")
    else:
        st = await p.status()
        print(f"AI ({st.provider}, model '{st.model}'):", "OK" if st.ready else st.message)
        for step in st.setup_instructions:
            print("   -", step)
        if st.available_models:
            print("   Installed models:", ", ".join(st.available_models[:10]))
    print("Security: ALLOW_PRIVATE_NETWORKS =", s.allow_private_networks, "(must be false in production)")

asyncio.run(main())
