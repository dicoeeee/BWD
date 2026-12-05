import pytest

from bwd.kernel.errors import ForbiddenError


def test_trusted_identity_and_untrusted_filters(ports):
    identity = ports.auth.resolve_caller(
        {"X-BWD-User": "alpha", "product": "beta", "project": "web", "is_bwd_reviewer": "true"}
    )
    assert identity.can_read("project:alpha/core")
    assert not identity.can_read("product:beta") and not identity.is_bwd_reviewer
    assert ports.auth.resolve_caller({"x-bwd-user": "reviewer"}).is_bwd_reviewer


@pytest.mark.parametrize("headers", [{}, {"x-bwd-user": "unknown"}])
def test_denies_unknown_user(ports, headers):
    with pytest.raises(ForbiddenError):
        ports.auth.resolve_caller(headers)
