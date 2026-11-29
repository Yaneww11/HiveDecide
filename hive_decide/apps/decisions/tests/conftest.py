from typing import Any

import pytest

from hive_decide.apps.decisions.tests.helpers import make_user


@pytest.fixture
def coordinator() -> Any:
    return make_user("coordinator@x.bg")


@pytest.fixture
def member() -> Any:
    return make_user("member@x.bg")


@pytest.fixture
def stranger() -> Any:
    return make_user("stranger@x.bg")
