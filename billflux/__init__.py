"""Module to create the app"""

from datetime import timedelta

from flask import Flask
from dynaconf import FlaskDynaconf
from flask_wtf import CSRFProtect
from sqlalchemy.exc import IntegrityError
from billflux.config import settings
from billflux.api import bp as api_bp
from billflux.api import api_error
from billflux.services.write_queue import WriteQueueMiddleware
from billflux.api import auth as api_auth
from billflux.api import dashboard as api_dashboard
from billflux.api import sales as api_sales
from billflux.api import bills as api_bills
from billflux.api import products as api_products
from billflux.api import accounts as api_accounts
from billflux.api import payments as api_payments
from billflux.api import categories as api_categories
from billflux.api import cash_register as api_cash_register
from billflux.api import customers as api_customers
from billflux.api import suppliers as api_suppliers
from billflux.api import pdv as api_pdv
from billflux.api import purchases as api_purchases
from billflux.api import schedule as api_schedule
from billflux.api import product_units as api_product_units
from billflux.api import settings as api_settings
from billflux.api import fiscal as api_fiscal
from billflux.api import audit as api_audit
from billflux.api import reports as api_reports
from billflux.api import inventory as api_inventory
from billflux.api import receivables as api_receivables
from billflux.api import tabs as api_tabs

csrf = CSRFProtect()


def _as_bool(value):
    """Normaliza flag vinda do settings/.env ("false" como string é truthy)."""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _seed_default_user():
    """Creates the default user from settings.toml if it does not exist."""
    from billflux.infra.repository.user_repository import UserRepository

    username = getattr(settings.auth, "username", None)
    password_hash = getattr(settings.auth, "password_hash", None)

    if not username or not password_hash:
        return

    repository = UserRepository()
    if repository.get_user_by_username(username) is None:
        repository.create_user(username=username, password_hash=password_hash)


def _seed_default_accounts():
    """Cria categorias padrão no plano de contas se a tabela estiver vazia."""
    from billflux.infra.repository.account_repository import AccountRepository

    repository = AccountRepository()
    if repository.get_accounts():
        return

    for name in ("Vendas", "Outras receitas"):
        repository.insert_account(name=name, type="receita")
    for name in (
        "Compras / Mercadorias",
        "Aluguel",
        "Água e Luz",
        "Internet",
        "Funcionários",
        "Impostos",
        "Outras despesas",
    ):
        repository.insert_account(name=name, type="despesa")


def _handle_integrity_error(error):
    """Conflito de vínculo (FK) vira JSON amigável em vez de 500 cru."""
    from flask import current_app

    current_app.logger.exception("IntegrityError: %s", error)
    return api_error(
        "Não foi possível concluir: registro vinculado a outros dados.", 409
    )


def _seed_default_payment_methods():
    """Cria as formas de pagamento padrão se a tabela estiver vazia e
    garante que a forma 'Fiado' exista mesmo em bancos já populados."""
    from billflux.infra.repository.payment_method_repository import (
        PaymentMethodRepository,
    )
    from billflux.services.credit import ensure_fiado_method

    repository = PaymentMethodRepository()
    if not repository.get_methods():
        for name in ("Dinheiro", "PIX", "Crédito", "Débito", "VR/VA"):
            repository.insert_method(name=name)

    ensure_fiado_method()


def create_app():
    """Function that creates the app"""

    app = Flask(__name__, static_folder=None)
    FlaskDynaconf(app, dynaconf_instance=settings)
    app.secret_key = settings.secret_key
    # ---- Sessão longa deslizante (PDV) ----
    # O cookie dura 24h e é renovado a cada requisição: só expira após
    # 24h SEM nenhuma atividade. Trocar o secret_key invalida todas as
    # sessões, então a chave precisa ser estável entre restarts.
    # (Atribuição direta: o Flask já traz defaults próprios e setdefault
    # seria ignorado.)
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=24)
    app.config["SESSION_REFRESH_EACH_REQUEST"] = True
    # O CSRF vale enquanto a sessão valer (sem expiração própria de 1h).
    app.config["WTF_CSRF_TIME_LIMIT"] = None
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = _as_bool(
        settings.get("session_cookie_secure", False)
    )
    # XML de NF-e (e o JSON ao redor) fica muito abaixo disso. Limita o corpo
    # para evitar consumo de memória por payload gigante.
    app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
    csrf.init_app(app)
    app.wsgi_app = WriteQueueMiddleware(app.wsgi_app)
    _seed_default_user()
    _seed_default_accounts()
    _seed_default_payment_methods()

    app.register_blueprint(api_bp)
    app.register_error_handler(IntegrityError, _handle_integrity_error)

    return app
