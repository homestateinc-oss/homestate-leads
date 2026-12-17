"""Connectors to public and licensed data sources. Each connector only uses documented public
APIs/downloads, identifies itself with a User-Agent, paginates politely and never bypasses access
controls. Collection functions return plain dicts; persistence lives in homestate.ingest."""
import httpx

from ..config import settings

USER_AGENT = "homestate-leads/0.1 (+public-records research)"


def client(timeout: float = 60.0) -> httpx.Client:
    ua = settings().nws_user_agent or USER_AGENT
    return httpx.Client(timeout=timeout, headers={"User-Agent": ua}, follow_redirects=True)
