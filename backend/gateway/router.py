import logging

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from api_models import models as m
from database.session import get_db
from gateway import service
from identity.deps import require_agent
from identity.errors import ApiError
from identity.service import AgentPrincipal

router = APIRouter(tags=["Gateway"])
log = logging.getLogger("agentguard.gateway")


@router.post("/gateway/execute", operation_id="gatewayExecute", response_model=m.GatewayResponse)
def gateway_execute(body: m.GatewayRequest, principal: AgentPrincipal = Depends(require_agent), db: Session = Depends(get_db)):
    try:
        return service.execute(db, principal, body)
    except ApiError:
        db.rollback()
        raise
    except Exception as e:  # fail closed: any unexpected error means nothing was executed
        db.rollback()
        log.exception("gateway failed closed")
        raise ApiError(503, "dependency_unavailable", "A security dependency is unavailable; nothing was executed") from e
