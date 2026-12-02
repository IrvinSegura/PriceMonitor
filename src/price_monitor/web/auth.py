"""Signing in to the dashboard with Google or Facebook.

Google speaks OpenID Connect, so its ID token says who the person is. Facebook Login is plain
OAuth 2.0: the access token is used once to ask the Graph API for the person's ID, name and
email. Either way the result is an Identity: the provider's own, never-reused ID for the
person (the "subject"), plus the name and email shown in the dashboard.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Protocol

from authlib.integrations.starlette_client import OAuth, OAuthError
from starlette.requests import Request
from starlette.responses import Response

from price_monitor.config import FACEBOOK, GOOGLE, Settings

logger = logging.getLogger(__name__)

GOOGLE_METADATA_URL = "https://accounts.google.com/.well-known/openid-configuration"
# Graph API versions last about two years; move this forward when Meta retires it.
FACEBOOK_GRAPH_VERSION = "v23.0"
FACEBOOK_AUTHORIZE_URL = f"https://www.facebook.com/{FACEBOOK_GRAPH_VERSION}/dialog/oauth"
FACEBOOK_GRAPH_URL = f"https://graph.facebook.com/{FACEBOOK_GRAPH_VERSION}/"


class SignInError(Exception):
    """The provider did not say who the person is; the message is safe to show."""


@dataclass(frozen=True)
class Identity:
    provider: str
    subject: str
    email: str | None
    name: str | None


class SignIn(Protocol):
    """The provider round trip. Tests stand in for the providers with their own."""

    providers: list[str]

    async def start(self, request: Request, provider: str, redirect_uri: str) -> Response: ...

    async def finish(self, request: Request, provider: str) -> Identity: ...


class OAuthSignIn:
    """Google and Facebook through Authlib. The "state" and PKCE values of a sign-in in
    progress live in the signed session cookie, so a forged callback is refused."""

    def __init__(self, settings: Settings) -> None:
        self._oauth = OAuth()
        configured = settings.sign_in_providers()
        if GOOGLE in configured:
            client_id, client_secret = configured[GOOGLE]
            self._oauth.register(
                GOOGLE,
                client_id=client_id,
                client_secret=client_secret,
                server_metadata_url=GOOGLE_METADATA_URL,
                client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
            )
        if FACEBOOK in configured:
            client_id, client_secret = configured[FACEBOOK]
            self._oauth.register(
                FACEBOOK,
                client_id=client_id,
                client_secret=client_secret,
                authorize_url=FACEBOOK_AUTHORIZE_URL,
                access_token_url=FACEBOOK_GRAPH_URL + "oauth/access_token",
                api_base_url=FACEBOOK_GRAPH_URL,
                client_kwargs={
                    "scope": "email public_profile",
                    "token_endpoint_auth_method": "client_secret_post",
                },
            )
        self.providers = list(configured)

    async def start(self, request: Request, provider: str, redirect_uri: str) -> Response:
        client: Any = self._oauth.create_client(provider)
        # Google: always let people pick the account, so a shared computer is no surprise.
        extra = {"prompt": "select_account"} if provider == GOOGLE else {}
        response: Response = await client.authorize_redirect(request, redirect_uri, **extra)
        return response

    async def finish(self, request: Request, provider: str) -> Identity:
        client: Any = self._oauth.create_client(provider)
        try:
            token = await client.authorize_access_token(request)
            if provider == GOOGLE:
                claims = token.get("userinfo") or {}
                return _identity(
                    provider,
                    claims.get("sub"),
                    # An unverified address could be anyone's: it is not kept.
                    claims.get("email") if claims.get("email_verified") else None,
                    claims.get("name") or claims.get("given_name"),
                )
            response = await client.get("me", params={"fields": "id,name,email"}, token=token)
            response.raise_for_status()
            data = response.json()
        except OAuthError as exc:
            raise SignInError(_oauth_problem(exc)) from None
        except Exception as exc:
            # The person gets a short "try again"; the log keeps the cause (a network error,
            # an answer in a new shape, or a bug here).
            logger.exception("Sign-in with %s failed", provider)
            raise SignInError("The sign-in could not be completed. Please try again.") from exc
        return _identity(provider, data.get("id"), data.get("email"), data.get("name"))


def sign_in_problem(settings: Settings) -> str | None:
    """What is wrong with half-configured sign-in, which would otherwise only show up as a
    confusing error the first time someone presses "Sign in"."""
    pairs = {
        "Google": ("PM_GOOGLE_CLIENT_ID", settings.google_client_id, settings.google_client_secret),
        "Facebook": (
            "PM_FACEBOOK_CLIENT_ID",
            settings.facebook_client_id,
            settings.facebook_client_secret,
        ),
    }
    for label, (variable, client_id, secret) in pairs.items():
        if bool(client_id) != bool(secret):
            secret_variable = variable.replace("_ID", "_SECRET")
            return f"{label} sign-in needs both {variable} and {secret_variable}."
    if settings.sign_in_providers() and not settings.dashboard_url.startswith(
        ("http://", "https://")
    ):
        return "PM_DASHBOARD_URL must start with http:// or https://."
    return None


def _identity(provider: str, subject: object, email: object, name: object) -> Identity:
    if not subject:
        raise SignInError("The sign-in provider did not say who you are. Please try again.")
    return Identity(
        provider=provider,
        subject=str(subject),
        email=str(email) if email else None,
        name=str(name) if name else None,
    )


def _oauth_problem(exc: OAuthError) -> str:
    if exc.error == "access_denied":
        return "The sign-in was cancelled."
    if exc.error == "mismatching_state":
        return "That sign-in expired or was started in another tab. Please try again."
    return "The sign-in could not be completed. Please try again."
