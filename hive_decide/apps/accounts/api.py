from django.http import HttpRequest
from ninja import Router, Status

from hive_decide.apps.accounts import services
from hive_decide.apps.accounts.schemas import LoginIn, RefreshIn, RegisterIn, TokenPairOut, UserOut

auth_router = Router(tags=["auth"])


@auth_router.post("/register", response={201: UserOut}, auth=None)
def register(request: HttpRequest, payload: RegisterIn):
    user = services.register_user(payload.email, payload.display_name, payload.password)
    return Status(201, user)


@auth_router.post("/token", response=TokenPairOut, auth=None)
def token(request: HttpRequest, payload: LoginIn):
    return services.login(payload.email, payload.password)


@auth_router.post("/token/refresh", response=TokenPairOut, auth=None)
def token_refresh(request: HttpRequest, payload: RefreshIn):
    return services.refresh_tokens(payload.refresh)


@auth_router.post("/logout", response={204: None})
def logout(request: HttpRequest, payload: RefreshIn):
    services.logout(request.auth, payload.refresh)
    return Status(204, None)


me_router = Router(tags=["me"])


@me_router.get("", response=UserOut)
def me(request: HttpRequest):
    # JWTAuth has already loaded the user from the token.
    return request.auth
