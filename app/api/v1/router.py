from fastapi import APIRouter, Depends

from app.api.deps import verify_api_key, verify_ops_key, verify_ops_network_access
from app.api.v1.routes.payments import router as payments_router


def build_api_v1_router(*, portfolio_extensions_enabled: bool) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    router.include_router(
        payments_router,
        dependencies=[Depends(verify_api_key)],
    )
    if portfolio_extensions_enabled:
        from app.api.v1.routes.ops import router as ops_router

        router.include_router(
            ops_router,
            dependencies=[Depends(verify_ops_network_access), Depends(verify_ops_key)],
        )
    return router
