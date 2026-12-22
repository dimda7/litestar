import logging
from pathlib import Path

from litestar import Controller, Litestar, get
from litestar.config.csrf import CSRFConfig
from litestar.connection.request import Request
from litestar.datastructures import CacheControlHeader
from litestar.di import Provide
from litestar.middleware.session.client_side import CookieBackendConfig
from litestar.openapi.config import OpenAPIConfig
from litestar.plugins.jinja import JinjaTemplateEngine
from litestar.response import Template
from litestar.static_files import create_static_files_router
from litestar.template.config import TemplateConfig

import db_manager
from config import settings
from controllers import actives_parser as actives_parser_package
from controllers import design_number_parser as design_number_parser_package
from controllers import parser as parser_package
from controllers import ptoir_parser as ptoir_parser_package
from controllers import techcard_parser as techcard_parser_package
from controllers.about import AboutController
from controllers.active_hierarchy import ActiveHierarchyController
from controllers.auth import AuthController
from controllers.jira import JiraController
from controllers.mileage_correction import MileageCorrectionController
from controllers.order_labor_costs import LaborCostsController
from controllers.order_parser import OrderParserController
from controllers.reports import ReportsController
from controllers.settings import SettingsController
from controllers.sql_console import SqlConsoleController
from controllers.train_parser import TrainParserController
from controllers.users import UsersController
from logging_config import configure_logging
from middleware import AuthMiddleware

configure_logging(level=settings.log_level)

session_config = CookieBackendConfig(secret=settings.session_secret)

# No separate secret: settings.session_secret is already stored in .env as a
# random hex string, and is used here to HMAC-sign the CSRF token (a different
# cryptographic purpose than encrypting the session cookie).
csrf_config = CSRFConfig(secret=settings.session_secret.hex())


def not_found_handler(request: Request, exc: Exception) -> Template:
    """Custom 404 page."""
    return Template(template_name="errors/404.html", status_code=404)


def server_error_handler(request: Request, exc: Exception) -> Template:
    """Custom 500 page. The full error goes to the log, the user gets no details."""
    logging.getLogger("app").error("Unhandled error on %s %s", request.method, request.url, exc_info=exc)
    return Template(template_name="errors/500.html", status_code=500)


class HomeController(Controller):
    path = "/"

    @get("/")
    async def home(self, request: Request) -> Template:
        """Home page."""
        user_id = request.session.get("user_id")
        fullname = request.session.get("fullname", "")
        return Template(
            template_name="index.html",
            context={
                "message": "Добро пожаловать на главную страницу!",
                "user_id": user_id,
                "fullname": fullname,
                "active_page": "home",
            },
        )


base_dir = Path(__file__).parent


# The file's mtime in the URL makes the browser fetch a changed script/style even
# if it cached the old one heuristically (the image before no-cache did not send
# Cache-Control, so browsers kept its api.js for days).
def static_url(path: str) -> str:
    return f"/static/{path}?v={int((base_dir / 'static' / path).stat().st_mtime)}"


jinja_engine = JinjaTemplateEngine(directory=base_dir / "templates")
jinja_engine.engine.globals["static_url"] = static_url
jinja_engine.register_template_callable("current_db_label", lambda context: db_manager.get_active_label())

app = Litestar(
    route_handlers=[
        # no-cache: the browser revalidates by ETag (a cheap 304) instead of keeping a
        # page script for days by heuristic, which would pair an old .js with new HTML.
        create_static_files_router(
            path="/static",
            directories=[base_dir / "static"],
            cache_control=CacheControlHeader(no_cache=True),
        ),
        HomeController,
        UsersController,
        AuthController,
        *parser_package.CONTROLLERS,
        *techcard_parser_package.CONTROLLERS,
        TrainParserController,
        *design_number_parser_package.CONTROLLERS,
        *actives_parser_package.CONTROLLERS,
        ActiveHierarchyController,
        *ptoir_parser_package.CONTROLLERS,
        OrderParserController,
        LaborCostsController,
        MileageCorrectionController,
        JiraController,
        ReportsController,
        SqlConsoleController,
        SettingsController,
        AboutController,
    ],
    template_config=TemplateConfig(
        engine=jinja_engine,
    ),
    dependencies={"db_session": Provide(db_manager.provide_db_session)},
    middleware=[session_config.middleware, AuthMiddleware],
    csrf_config=csrf_config,
    exception_handlers={
        404: not_found_handler,
        500: server_error_handler,
    },
    on_shutdown=[db_manager.dispose_all],
    openapi_config=OpenAPIConfig(
        title="Grom API",
        version="1.0.0",
        description="API для управления данными моделей поездов (grom). Включает парсинг Excel, валидацию и атомарные операции с БД.",
    ),
)

if __name__ == "__main__":
    # import subprocess
    # import sys

    # subprocess.run(
    #    [sys.executable, "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", str(settings.server_port)],
    #    check=True,
    # )

    import uvicorn

    uvicorn.run(
        "app:app",  # format is "module_name:app_variable_name"
        host="0.0.0.0",
        port=settings.server_port,
        # reload=False  # <--- IMPORTANT: keep this off when debugging in PyCharm!
    )
