"""Portal approval requests and administrative decisions."""
from flask import g, jsonify, request
from flask_smorest import Blueprint
from rpt_common.models import Entity
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from portal_backend.auth import require_access_token
from portal_backend.database import begin_write, get_session_factory
from portal_backend.models import ApprovalEvent, PersonalSiteAllowance, PersonalSiteRequest
from portal_backend.utils.authorization import can_manage_entity, is_system_super_admin
from portal_backend.utils.http import failure

approvals_bp = Blueprint("approvals", __name__, description="Approval requests and decisions.")


@approvals_bp.errorhandler(RuntimeError)
def database_unavailable(_error):
    return failure("database_unavailable", 503)


def event(session, kind, target, action, actor, reason=None):
    record = ApprovalEvent(kind=kind, target=str(target), action=action, actor=actor, reason=reason)
    session.add(record)
    return record


def latest_submission_id(session, user_id):
    return session.scalar(
        select(ApprovalEvent.id)
        .where(ApprovalEvent.kind == "personal_site", ApprovalEvent.target == user_id,
               ApprovalEvent.action == "submitted")
        .order_by(ApprovalEvent.id.desc())
        .limit(1)
    )


def body():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else {}


def reason_from(data, required=False):
    reason = data.get("reason")
    if reason is None and not required:
        return None
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 2000:
        raise ValueError("reason_required")
    return reason.strip()


@approvals_bp.get("/api/v1/personal-site-request")
@require_access_token
def get_personal_request():
    with get_session_factory()() as session:
        subject = g.access_token_claims["sub"]
        allowance = session.get(PersonalSiteAllowance, subject)
        item = session.get(PersonalSiteRequest, subject)
        return jsonify(max_sites=allowance.max_sites if allowance else 0,
                       status=item.status if item else None, reason=item.reason if item else None)


@approvals_bp.post("/api/v1/personal-site-request")
@require_access_token
def submit_personal_request():
    subject = g.access_token_claims["sub"]
    try:
        with get_session_factory()() as session:
            begin_write(session)
            allowance = session.scalar(select(PersonalSiteAllowance).where(PersonalSiteAllowance.user_id == subject).with_for_update())
            if allowance is None:
                allowance = PersonalSiteAllowance(user_id=subject, max_sites=0)
                session.add(allowance)
                session.flush()
            if allowance.max_sites > 0:
                return failure("personal_site_allowance_exists", 409)
            item = session.get(PersonalSiteRequest, subject)
            if item and item.status == "pending":
                return failure("request_already_pending", 409)
            if item is None:
                item = PersonalSiteRequest(user_id=subject, status="pending")
                session.add(item)
            item.status, item.reason = "pending", None
            event(session, "personal_site", subject, "submitted", subject)
            session.commit()
            return jsonify(status="pending"), 201
    except IntegrityError:
        return failure("request_already_pending", 409)


@approvals_bp.get("/api/v1/approvals")
@require_access_token
def list_approvals():
    if not is_system_super_admin(g.access_token_claims):
        return failure("forbidden", 403)
    with get_session_factory()() as session:
        entities = session.scalars(select(Entity).where(Entity.approval_status == "pending").order_by(Entity.id)).all()
        requests = session.scalars(select(PersonalSiteRequest).where(PersonalSiteRequest.status == "pending").order_by(PersonalSiteRequest.user_id)).all()
        return jsonify(entities=[{"id": e.id, "name": e.name, "owner_user_id": e.owner_user_id} for e in entities], requests=[{"user_id": r.user_id, "submission_id": latest_submission_id(session, r.user_id)} for r in requests])


@approvals_bp.post("/api/v1/approvals/personal-site/<path:user_id>")
@require_access_token
def decide_personal_request(user_id):
    claims = g.access_token_claims
    if not is_system_super_admin(claims):
        return failure("forbidden", 403)
    data = body()
    action = data.get("action")
    if not isinstance(action, str) or action not in {"approve", "reject", "remove"}:
        return failure("invalid_action", 400)
    try:
        reason = reason_from(data, action == "reject")
    except ValueError:
        return failure("reason_required", 400)
    with get_session_factory()() as session:
        begin_write(session)
        allowance = session.scalar(select(PersonalSiteAllowance).where(PersonalSiteAllowance.user_id == user_id).with_for_update())
        item = session.get(PersonalSiteRequest, user_id)
        if allowance is None or (action != "remove" and (item is None or item.status != "pending")):
            return failure("request_not_found", 404)
        if action == "remove" and allowance.max_sites == 0:
            return failure("personal_site_allowance_absent", 409)
        if action != "remove":
            submission_id = data.get("submission_id")
            if type(submission_id) is not int or submission_id != latest_submission_id(session, user_id):
                return failure("request_changed", 409)
        if action == "remove":
            allowance.max_sites = 0
            if item:
                item.status, item.reason = "removed", reason
        else:
            item.status = "approved" if action == "approve" else "rejected"
            item.reason = reason
            if action == "approve":
                allowance.max_sites = 1
        event(session, "personal_site", user_id, action, claims["sub"], reason)
        session.commit()
        return jsonify(status=item.status if item else "removed", max_sites=allowance.max_sites)


@approvals_bp.post("/api/v1/orgs/<int:entity_id>/approval")
@require_access_token
def entity_approval(entity_id):
    claims, data = g.access_token_claims, body()
    action = data.get("action")
    if not isinstance(action, str) or action not in {"approve", "reject", "suspend", "resubmit", "reapprove"}:
        return failure("invalid_action", 400)
    if action != "resubmit" and not is_system_super_admin(claims):
        return failure("forbidden", 403)
    try:
        reason = reason_from(data, action == "reject")
    except ValueError:
        return failure("reason_required", 400)
    with get_session_factory()() as session:
        begin_write(session)
        entity = session.scalar(select(Entity).where(Entity.id == entity_id).with_for_update())
        if entity is None:
            return failure("entity_not_found", 404)
        if action == "resubmit" and not can_manage_entity(session, entity_id, claims):
            return failure("forbidden", 403)
        current_version = session.scalar(select(ApprovalEvent.id).where(ApprovalEvent.kind == "entity", ApprovalEvent.target == str(entity_id)).order_by(ApprovalEvent.id.desc()).limit(1))
        version = data.get("approval_version")
        if "approval_version" not in data or (version is not None and type(version) is not int) or version != current_version:
            return failure("approval_changed", 409)
        allowed = {"approve": {"pending"}, "reapprove": {"suspended"}, "reject": {"pending"}, "suspend": {"approved"}, "resubmit": {"rejected"}}
        if entity.approval_status not in allowed[action]:
            return failure("invalid_approval_transition", 409)
        entity.approval_status = {"approve": "approved", "reapprove": "approved", "reject": "rejected", "suspend": "suspended", "resubmit": "pending"}[action]
        decision = event(session, "entity", entity_id, action, claims["sub"], reason)
        session.commit()
        return jsonify(approval_status=entity.approval_status, approval_version=decision.id)


@approvals_bp.get("/api/v1/approvals/history/<kind>/<path:target>")
@require_access_token
def approval_history(kind, target):
    claims = g.access_token_claims
    if kind not in {"entity", "personal_site"}:
        return failure("not_found", 404)
    with get_session_factory()() as session:
        allowed = is_system_super_admin(claims)
        if kind == "personal_site":
            allowed = allowed or target == claims["sub"]
        elif target.isdigit():
            allowed = allowed or can_manage_entity(session, int(target), claims)
        if not allowed:
            return failure("forbidden", 403)
        entries = session.scalars(select(ApprovalEvent).where(ApprovalEvent.kind == kind, ApprovalEvent.target == target).order_by(ApprovalEvent.id)).all()
        return jsonify(events=[{"action": e.action, "actor": e.actor, "reason": e.reason, "created_at": e.created_at.isoformat()} for e in entries])
