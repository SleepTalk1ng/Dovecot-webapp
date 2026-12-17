import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ai_matcher import GigaChatMatcher
from arrival_api import arrival_error_response, router as arrival_router
from doveadm import Doveadm
from doveadm_search import DoveadmSearchRepository
from mail_arrival import ArrivalError, InboxService, MailFolder, MailScope, watch_inbox
from mail_match import MailLookup, MatchService
from mail_search import SearchService
from match_api import router as match_router
from project_store import SessionProjectRepository
from projects import ProjectService
from search_api import router as search_router
from settings import environment_value, mail_settings, webhook_settings
from webhook_notifier import WebhookNotifier
from webhook_store import WebhookStore


CATALOG_PATH = Path(__file__).with_name("demo_catalog.json")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    client = Doveadm()
    async with AsyncExitStack() as resources:
        rules = mail_settings()
        scope = MailScope(client, rules)
        store = None
        notifier = None
        webhook = webhook_settings()
        if webhook is not None:
            legacy_folder = MailFolder(client.user, client.mailbox)
            store = await asyncio.to_thread(WebhookStore, webhook.state_file, legacy_folder)
            http_client = await resources.enter_async_context(httpx.AsyncClient(timeout=webhook.timeout))
            notifier = WebhookNotifier(http_client, webhook, rules, store)

        ai_matcher = GigaChatMatcher.from_environment()
        if ai_matcher is not None:
            resources.push_async_callback(ai_matcher.aclose)
        project_service = ProjectService(SessionProjectRepository(CATALOG_PATH))
        demo_enabled = (
            client.demo_delivery and rules.includes_user(client.user) and rules.includes_mailbox(client.mailbox)
        )
        inbox = InboxService(
            user=client.user, mailbox=client.mailbox,
            demo_delivery=demo_enabled,
            project_service=project_service, delivery=client, resolver=ai_matcher,
        )
        app.state.inbox = inbox
        app.state.project_service = project_service
        search_repository = DoveadmSearchRepository(client, scope)
        app.state.search_service = SearchService(search_repository)
        app.state.match_service = MatchService(MailLookup(scope, search_repository), ai_matcher)

        async with asyncio.TaskGroup() as workers:
            tasks = [workers.create_task(watch_inbox(scope, inbox, store, notifier))]
            if ai_matcher is not None:
                tasks.append(workers.create_task(inbox.process_ai()))
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()


app = FastAPI(title="Общая почта", lifespan=lifespan)
allowed_hosts = [host.strip() for host in environment_value("APP_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
app.include_router(search_router, prefix="/api/v1", tags=["Search"])
app.include_router(match_router, prefix="/api/v1", tags=["Matching"])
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
