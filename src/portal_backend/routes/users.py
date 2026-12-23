"""Search the deployment-synchronized user directory."""

from flask import g, jsonify
from flask_smorest import Blueprint
from marshmallow import RAISE
from sqlalchemy import String, cast, func, or_, select

from portal_backend.api_sec.schemas import (
    AdminUserListQuerySchema,
    UpdateUserSchema,
    UserSearchArgsSchema,
)
from portal_backend.auth import require_access_token
from portal_backend.database import get_session_factory
from portal_backend.models import PortalUser
from portal_backend.utils.authorization import is_system_super_admin
from portal_backend.utils.http import failure
from portal_backend.utils.pagination import paginated_response

users_bp = Blueprint("users", __name__, description="Synchronized user directory.")


@users_bp.get("/api/v1/users")
@require_access_token
@users_bp.doc(summary="Search synchronized users by name or call sign", security=[{"bearerAuth": []}])
@users_bp.arguments(UserSearchArgsSchema, location="query")
def search_users(args):
    term = args["q"].strip()
    if len(term) < 2:
        return jsonify(items=[])
    pattern = f"%{term}%"
    try:
        with get_session_factory()() as session:
            users = session.scalars(
                select(PortalUser)
                .where(
                    or_(
                        PortalUser.display_name.ilike(pattern),
                        PortalUser.username.ilike(pattern),
                        cast(PortalUser.call_signs, String).ilike(pattern),
                    )
                )
                .order_by(PortalUser.display_name, PortalUser.subject)
                .limit(25)
            ).all()
            return jsonify(
                items=[
                    {
                        "subject": user.subject,
                        "display_name": user.display_name,
                        "call_signs": user.call_signs,
                    }
                    for user in users
                ]
            )
    except RuntimeError:
        return failure("database_unavailable", 503)


def _admin_user(user):
    return {"subject": user.subject, "display_name": user.display_name,
            "username": user.username, "call_signs": user.call_signs}


@users_bp.get("/api/v1/admin/users")
@require_access_token
@users_bp.arguments(AdminUserListQuerySchema, location="query", unknown=RAISE)
def list_admin_users(args):
    if not is_system_super_admin(g.access_token_claims):
        return failure("system_super_admin_required", 403)
    try:
        with get_session_factory()() as session:
            statement = select(PortalUser)
            if args["q"].strip():
                pattern = f"%{args['q'].strip()}%"
                statement = statement.where(or_(PortalUser.display_name.ilike(pattern),
                    PortalUser.username.ilike(pattern), PortalUser.subject.ilike(pattern),
                    cast(PortalUser.call_signs, String).ilike(pattern)))
            total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
            users = session.scalars(statement.order_by(PortalUser.display_name, PortalUser.subject)
                .offset((args["page"] - 1) * args["page_size"]).limit(args["page_size"])).all()
            pagination = {"page": args["page"], "page_size": args["page_size"], "total": total,
                          "pages": max(1, (total + args["page_size"] - 1) // args["page_size"])}
            return jsonify(paginated_response([_admin_user(user) for user in users], pagination))
    except RuntimeError:
        return failure("database_unavailable", 503)


@users_bp.patch("/api/v1/admin/users")
@require_access_token
@users_bp.arguments(UpdateUserSchema)
def update_admin_user(data):
    if not is_system_super_admin(g.access_token_claims):
        return failure("system_super_admin_required", 403)
    try:
        with get_session_factory()() as session, session.begin():
            user = session.get(PortalUser, data.pop("subject"))
            if user is None:
                return failure("user_not_found", 404)
            for key, value in data.items():
                if key == "username" and value is not None:
                    value = value.strip() or None
                setattr(user, key, value)
            session.flush()
            return jsonify(_admin_user(user))
    except RuntimeError:
        return failure("database_unavailable", 503)
