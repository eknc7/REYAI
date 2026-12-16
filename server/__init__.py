"""Modular REYAI HTTP Server Package.

Split out of the legacy monolith `reyai_ui_server.py`:
- `server.constants`: shared constants, chat modes, widget registry, role scopes, layout validators
- `server.security_auth`: LocalSecuritySessionManager, EndpointRateLimiter, challenge/CSRF guards
- `server.chat_mixin`: ChatBackendMixin, _ThinkStreamFilter
- `server.models_mixin`: ModelsBackendMixin
- `server.knowledge_mixin`: KnowledgeBackendMixin
- `server.routes_chat`, `server.routes_models`, `server.routes_knowledge`: domain HTTP routers
- `server.http_server`: ReyaiHTTPServer, ReyaiRequestHandler
"""

from server.chat_mixin import ChatBackendMixin, _ThinkStreamFilter
from server.constants import (
    ALLOWED_BIND_HOSTS,
    APPROVAL_CARD_SCHEMA_FIELDS,
    BUILTIN_CHAT_MODES,
    CHAT_MODE_CODE_ASSISTANT,
    CHAT_MODE_DOCUMENT_EXPERT,
    CHAT_MODE_GENERAL,
    CHAT_MODE_SKILL_PREFIX,
    CHAT_MODE_STUDY_COACH,
    CHAT_MODE_SUMMARIZER,
    CHAT_MODE_TEXT_EDITOR,
    CSP_HEADER,
    DEFAULT_PORT,
    LARGE_MESSAGE_RAG_THRESHOLD,
    MAX_REQUEST_BODY_BYTES,
    MAX_UPLOAD_BODY_BYTES,
    ROLE_SCOPES,
    WIDGET_REGISTRY,
    default_home_layout,
    validate_home_layout_payload,
)
from server.http_server import ReyaiHTTPServer, ReyaiRequestHandler
from server.knowledge_mixin import KnowledgeBackendMixin
from server.models_mixin import ModelsBackendMixin
from server.security_auth import EndpointRateLimiter, LocalSecuritySessionManager, _PayloadTooLargeError

__all__ = [
    "ALLOWED_BIND_HOSTS",
    "APPROVAL_CARD_SCHEMA_FIELDS",
    "BUILTIN_CHAT_MODES",
    "CHAT_MODE_CODE_ASSISTANT",
    "CHAT_MODE_DOCUMENT_EXPERT",
    "CHAT_MODE_GENERAL",
    "CHAT_MODE_SKILL_PREFIX",
    "CHAT_MODE_STUDY_COACH",
    "CHAT_MODE_SUMMARIZER",
    "CHAT_MODE_TEXT_EDITOR",
    "CSP_HEADER",
    "DEFAULT_PORT",
    "LARGE_MESSAGE_RAG_THRESHOLD",
    "MAX_REQUEST_BODY_BYTES",
    "MAX_UPLOAD_BODY_BYTES",
    "ROLE_SCOPES",
    "WIDGET_REGISTRY",
    "ChatBackendMixin",
    "EndpointRateLimiter",
    "KnowledgeBackendMixin",
    "LocalSecuritySessionManager",
    "ModelsBackendMixin",
    "ReyaiHTTPServer",
    "ReyaiRequestHandler",
    "_PayloadTooLargeError",
    "_ThinkStreamFilter",
    "default_home_layout",
    "validate_home_layout_payload",
]
