import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ai_matcher import GigaChatMatcher
from arrival_api import arrival_error_response, router as arrival_router
from doveadm import Doveadm
from doveadm_search import DoveadmSearchRepository
from mail_arrival import ArrivalError, InboxService, watch_inbox
from mail_search import SearchService
from project_store import JsonProjectRepository
from projects import ProjectService
from search_api import router as search_router
from settings import environment_value


CATALOG_PATH = Path(__file__).with_name("demo_catalog.json")
STATE_PATH = Path(environment_value("PROJECTS_STATE_PATH") or Path(__file__).with_name("created-projects.json"))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    client = Doveadm()
    ai_matcher = GigaChatMatcher.from_environment()
    tasks: list[asyncio.Task[None]] = []
    try:
        project_service = ProjectService(JsonProjectRepository(CATALOG_PATH, STATE_PATH))
        inbox = InboxService(
            user=client.user, mailbox=client.mailbox, demo_delivery=client.demo_delivery,
            project_service=project_service, delivery=client, resolver=ai_matcher,
        )
        app.state.inbox = inbox
        app.state.project_service = project_service
        app.state.search_service = SearchService(DoveadmSearchRepository(client))

        tasks.append(asyncio.create_task(watch_inbox(client, inbox)))
        if ai_matcher is not None:
            tasks.append(asyncio.create_task(inbox.process_ai()))
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if ai_matcher is not None:
            await ai_matcher.aclose()


app = FastAPI(title="Входящие письма", lifespan=lifespan)
allowed_hosts = [host.strip() for host in environment_value("APP_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
app.include_router(search_router, prefix="/api/v1", tags=["Search"])
app.include_router(arrival_router)
app.add_exception_handler(ArrivalError, arrival_error_response)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=environment_value("APP_HOST", "127.0.0.1"),
        port=int(environment_value("APP_PORT", "8001")),
        timeout_graceful_shutdown=int(environment_value("APP_GRACEFUL_SHUTDOWN_TIMEOUT", "2")),
    )
