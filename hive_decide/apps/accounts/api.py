from django.http import HttpRequest
from ninja import Router, Status

from hive_decide.apps.accounts import services
from hive_decide.apps.accounts.schemas import RegisterIn, UserOut

auth_router = Router(tags=["auth"])


@auth_router.post("/register", response={201: UserOut}, auth=None)
def register(request: HttpRequest, payload: RegisterIn):
    user = services.register_user(payload.email, payload.display_name, payload.password)
    return Status(201, user)


me_router = Router(tags=["me"])


@me_router.get("", response=UserOut)
def me(request: HttpRequest):
    # JWTAuth has already loaded the user from the token.
    return request.auth
