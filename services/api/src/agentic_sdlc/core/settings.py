"""Runtime configuration. All values come from environment variables (prefix-free) or `.env`."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[5]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "test", "staging", "production"] = "development"
    database_url: str = "postgresql+psycopg://sdlc:sdlc@localhost:5432/sdlc"
    # Connections per process: up to pool_size + max_overflow for requests and jobs, plus up to 5 for
    # rate limits and token bookkeeping. Keep the total over all pods below max_connections.
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    db_pool_timeout_s: int = Field(default=30, ge=1)  # wait for a free connection, then fail
    db_pool_recycle_s: int = Field(default=1800, ge=-1)  # replace older connections; -1: never
    # DEBUG for local troubleshooting (./dev.sh --debug); "text" is readable in a terminal,
    # "json" is what log pipelines parse (the default, and what production should use).
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"
    sql_echo: bool = False

    # Storage and working directories
    data_dir: Path = REPO_ROOT / "var"
    migrations_dir: Path = REPO_ROOT / "services" / "api" / "migrations"  # readiness checks the schema head
    skills_dir: Path = REPO_ROOT / "skills"
    fixtures_dir: Path = REPO_ROOT / "samples"
    model_registry_path: Path = Path(__file__).resolve().parents[1] / "config" / "models.yaml"

    # Whether every API and worker process sees the same data_dir. If not (each pod has its own), it holds
    # only copies: files must be in S3, and unpushed agent branches go there too (projects.repositories).
    data_dir_shared: bool = True
    # Where uploads and release artifacts are kept (core.storage): a directory under data_dir, or an
    # S3-compatible bucket. AWS credentials come from the standard chain, not from settings.
    storage_backend: Literal["local", "s3"] = "local"
    storage_s3_bucket: str | None = None
    storage_s3_prefix: str = "orqivon"
    storage_s3_region: str | None = None
    storage_s3_endpoint_url: str | None = None  # MinIO, Ceph, R2...; unset: AWS
    storage_s3_http_hosts: list[str] = Field(default_factory=list)  # may be reached without TLS
    storage_s3_kms_key_id: str | None = None  # server-side encryption by S3 itself
    # Encrypt objects before they are stored (core.encryption).
    storage_encryption: Literal["none", "local", "vault", "aws_kms"] = "none"
    storage_encryption_keys: str | None = Field(default=None, repr=False)  # <id>:<base64>[,...]
    storage_vault_url: str | None = None
    storage_vault_mount: str = "transit"
    storage_vault_key: str = "orqivon"
    storage_vault_token_env: str = "VAULT_TOKEN"  # noqa: S105 - a variable name
    storage_kms_key_id: str | None = None

    # Authentication
    auth_mode: Literal["token"] = "token"
    dev_seed_users: bool = True
    api_token_max_days: int = Field(default=365, ge=1)  # longest life of an API token
    # Approval gates that need multi-factor authentication, verified by the identity provider within
    # the last approval_mfa_max_age_minutes: architecture, implementation_scope, release_staging,
    # release_production.
    approval_mfa_gates: list[
        Literal["architecture", "implementation_scope", "release_staging", "release_production"]
    ] = Field(default_factory=list)
    approval_mfa_max_age_minutes: int = Field(default=60, ge=1)

    # Data lifecycle (lifecycle/). 0 keeps that kind of data until its project is deleted.
    project_deletion_grace_days: int = Field(default=7, ge=0, le=90)
    retention_checkpoints_days: int = Field(default=30, ge=0)  # LangGraph state of finished runs
    retention_jobs_days: int = Field(default=30, ge=0)  # finished queue entries
    retention_tokens_days: int = Field(default=90, ge=0)  # expired or revoked tokens
    retention_agent_traces_days: int = Field(default=0, ge=0)  # agent inputs, outputs, tool calls
    retention_events_days: int = Field(default=0, ge=0)  # the activity feed

    # Uploads
    max_upload_bytes: int = 10 * 1024 * 1024
    max_docx_entries: int = 2000
    max_docx_uncompressed_bytes: int = 60 * 1024 * 1024

    # Rate limiting (per token, per process)
    rate_limit_per_minute: int = 600
    rate_limit_backend: Literal["postgres", "memory"] = "postgres"  # postgres: shared by all replicas
    metrics_token_env: str = "METRICS_TOKEN"  # noqa: S105 - name of the variable, not a secret

    # Sandbox
    # Work-tool integrations (Jira, Azure Boards, Confluence, Slack, Teams): see integrations.worktools.
    integrations_file: Path | None = None
    # Optional classifier for instructions aimed at an AI in uploaded documents: see security.injection.
    injection_guard_url: str | None = None
    injection_guard_labels: list[str] = Field(default_factory=lambda: ["injection", "jailbreak", "malicious"])
    injection_guard_threshold: float = Field(default=0.8, ge=0, le=1)
    injection_guard_timeout_s: float = Field(default=10.0, gt=0)
    # Custom roles and approval rules: see auth.custom.
    policy_file: Path | None = None
    integrations: str | None = None  # JSON list, alternative to the file
    integrations_insecure_http_hosts: list[str] = Field(default_factory=list)
    # Security scanning of target repositories. Dependency advisories come from a mirrored OSV
    # directory (preferred for self-hosted installs) or an OSV-compatible API (sends package names
    # and versions only). With neither, the dependency scan reports "not configured".
    security_advisory_dir: Path | None = None
    security_osv_api_url: str | None = None
    sandbox_backend: Literal["namespace", "docker", "none"] = "namespace"
    sandbox_uid: int = 64000
    sandbox_masked_paths: list[str] = Field(
        default_factory=lambda: ["/root", "/etc/agentic-sdlc", "/var/lib/postgresql", "/home"]
    )
    # Toolchain available inside the sandbox (must be outside masked paths). `make sandbox-toolchain`
    # creates /opt/asw-sandbox with pytest; container images install it into the system Python.
    sandbox_python: str = "/opt/asw-sandbox/bin/python"
    # Disposable workspaces live outside every masked path so the sandbox can see them.
    workspaces_root: Path = Path("/var/tmp/asw-workspaces")  # noqa: S108 - dedicated, 0711
    sandbox_timeout_s: int = 120
    sandbox_memory_bytes: int = 2 * 1024**3
    sandbox_cpu_seconds: int = 120
    sandbox_max_processes: int = 128
    sandbox_max_file_bytes: int = 100 * 1024 * 1024
    # Built from infrastructure/docker/sandbox.Dockerfile (setup.sh builds it): Python + pytest at
    # /opt/asw-sandbox, as the namespace sandbox expects. A plain python image lacks that toolchain.
    sandbox_docker_image: str = "orqivon-sandbox:1"
    sandbox_docker_runtime: str | None = None  # e.g. "runsc" (gVisor)
    # Extra toolchain directories on the sandbox PATH (Go, Node, JDK, .NET...). Each must be owned by
    # root and not writable by the sandbox user; the sandbox refuses to start otherwise. Empty: the
    # directories of `go`, `node`, `java`, `mvn`, `gradle` and `dotnet` found on the worker's PATH.
    sandbox_tool_paths: list[str] | None = None
    # Read-only dependency caches tests may use offline, by name: m2 (Maven), gradle, nuget, npm.
    # Tests never get network access; dependencies must be vendored or present in these caches.
    sandbox_dependency_caches: dict[str, str] = Field(default_factory=dict)
    # Upper bound for runtimes that reserve large virtual memory (JVM, .NET) and ask for more than
    # sandbox_memory_bytes of address space.
    sandbox_max_address_space_bytes: int = 16 * 1024**3
    # Namespace backend: build a fresh root (read-only /usr, toolchains, caches, a minimal /etc,
    # private /dev /proc /tmp, the workspace) and pivot_root into it, so no other host file is visible.
    # False falls back to masking `sandbox_masked_paths` on the shared host root (weaker).
    sandbox_isolated_root: bool = True
    sandbox_extra_ro_paths: list[str] = Field(default_factory=list)
    # /etc entries tools need, bound read-only (globs allowed): dynamic linker cache, CA bundle,
    # Debian alternatives (e.g. /usr/bin/java), JDK configuration.
    sandbox_root_etc: list[str] = Field(
        default_factory=lambda: [
            "/etc/ld.so.cache",
            "/etc/ld.so.conf",
            "/etc/ld.so.conf.d",
            "/etc/alternatives",
            "/etc/java-*",
            "/etc/ssl/certs",
            "/etc/localtime",
            "/etc/mime.types",
        ]
    )

    # Model layer
    model_endpoint_url: str | None = None  # OpenAI-compatible endpoint (e.g. vLLM)
    model_endpoint_api_key: str | None = None
    # The quick way to connect one model: its name as the server lists it. It is used for every task, in
    # place of the registry's own entries for MODEL_ENDPOINT_URL. For several models, write a registry.
    model_name: str | None = None
    model_context_window: int = Field(default=32768, ge=4096)
    # Unset: a server on this machine or a private network is self-hosted, any other is external.
    model_endpoint_privacy: Literal["self_hosted", "external"] | None = None
    # What it costs, in US dollars per million tokens, so that spending limits apply to it.
    model_input_price: float = Field(default=0.0, ge=0)
    model_output_price: float = Field(default=0.0, ge=0)
    allow_mock_models: bool = False  # mock provider may be routed to only when explicitly enabled
    # Whether skills may send project content to models on endpoints declared `privacy: external`
    # (hosted APIs). Default: only self-hosted models. Projects can narrow this, never widen it.
    model_privacy_policy: Literal["self_hosted_only", "any"] = "self_hosted_only"
    # Single sign-on and provisioning (auth/identity.py). public_base_url is where the API is
    # reachable from browsers (OIDC redirect URI); web_base_url is the web app (post-sign-in).
    identity_config_file: str | None = None
    public_base_url: str = "http://localhost:8000"
    web_base_url: str = "http://localhost:5173"
    sso_session_hours: int = Field(default=12, ge=1, le=24 * 7)
    oidc_insecure_http_issuers: list[str] = Field(default_factory=list)  # tests and labs only
    # Name of the variable holding the token the IdP's SCIM client authenticates with.
    scim_token_env: str = "SCIM_BEARER_TOKEN"  # noqa: S105 - a variable name, not a secret
    # Git hosting connections (integrations/git_hosting.py): a YAML file and/or a JSON list.
    git_connections_file: str | None = None
    git_connections: str | None = None
    # Hosts that may be reached over plain http for git and hosting APIs (tests and air-gapped labs
    # only; never in production).
    git_insecure_http_hosts: list[str] = Field(default_factory=list)
    # How long a run waits for external CI on its pull request, and how often it checks.
    external_ci_timeout_s: int = 7200
    external_ci_poll_s: int = Field(default=60, ge=1)

    # Knowledge graph (knowledge/, ADR-0007). Postgres stays the source of truth: the graph is a
    # projection of each project's records onto the ORQIVON SDLC ontology. Traceability queries
    # (knowledge.trace, knowledge.impact, knowledge.gaps) are computed locally and always work.
    # With knowledge_backend="trustgraph" the graph is also pushed to TrustGraph, which adds
    # GraphRAG answers (knowledge.ask) and SPARQL over the same graph.
    knowledge_backend: Literal["none", "trustgraph"] = "none"
    knowledge_trustgraph_url: str = "http://localhost:8088"
    knowledge_trustgraph_token_env: str = "TRUSTGRAPH_TOKEN"  # noqa: S105 - a variable name
    knowledge_trustgraph_workspace: str = "default"
    knowledge_trustgraph_flow: str = "default"
    knowledge_trustgraph_collection_prefix: str = Field(default="orqivon", pattern=r"^[a-z][a-z0-9-]{0,30}$")
    # Where the model TrustGraph answers with runs. knowledge.ask sends project content to it, so an
    # "external" model is refused unless MODEL_PRIVACY_POLICY (and the project) allow external models.
    knowledge_trustgraph_model_privacy: Literal["self_hosted", "external"] = "self_hosted"
    # Compute entity embeddings with TrustGraph's embeddings service so GraphRAG can find entities.
    knowledge_trustgraph_embeddings: bool = True
    # Plain-http hosts TrustGraph may be reached on (in-cluster service names). Unlike the lists
    # above this is allowed in production, because TrustGraph is usually a sibling service; any
    # other host must be https there.
    knowledge_trustgraph_http_hosts: list[str] = Field(default_factory=lambda: ["localhost", "trustgraph"])
    knowledge_timeout_s: float = Field(default=30.0, gt=0, le=600)
    knowledge_max_retries: int = Field(default=3, ge=0, le=10)
    knowledge_breaker_threshold: int = Field(default=5, ge=1)
    knowledge_breaker_cooldown_s: float = Field(default=60.0, ge=1)
    knowledge_sync_debounce_s: int = Field(default=30, ge=0, le=3600)
    knowledge_batch_triples: int = Field(default=1000, ge=100, le=100_000)  # per import message
    knowledge_import_timeout_s: float = Field(default=600.0, gt=0)  # until all triples have arrived
    knowledge_max_triples: int = Field(default=500_000, ge=1000)
    knowledge_max_literal_chars: int = Field(default=4000, ge=200)
    # Extra domain packs (*.yaml) beside the built-in ones, e.g. a firm's own glossary (ADR-0008).
    knowledge_domain_stale_days: int = Field(default=183, ge=1)  # warn when a pack is older
    knowledge_domain_packs_dir: str | None = None
    # Characters of domain reference added to each document section the BA agent analyses (0: off).
    knowledge_domain_reference_chars: int = Field(default=2400, ge=0, le=8000)

    # Deployment
    production_deploy_enabled: bool = False

    # Deployment targets (GitHub Actions, Jenkins, Azure Pipelines, Argo CD): `deploy_targets:` in
    # INTEGRATIONS_FILE, or this JSON list. See integrations.deploy_targets.
    deploy_targets: str | None = None
    # Signed event webhooks: `webhooks:` in INTEGRATIONS_FILE, or this JSON list. See integrations.webhooks.
    webhooks: str | None = None
    deploy_poll_s: int = Field(default=30, ge=1)

    # Workflow default limits
    max_repair_attempts: int = 3
    max_architecture_revisions: int = 3
    max_model_calls: int = 200
    max_tokens: int = 2_000_000
    max_cost_usd: float = 25.0
    # Across the whole workspace per calendar month (UTC); unset: no limit. Projects can set their own.
    max_cost_usd_per_month: float | None = Field(default=None, ge=0)
    max_wall_clock_s: int = 3600

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    @field_validator("model_endpoint_privacy", mode="before")
    @classmethod
    def _empty_is_unset(cls, v: Any) -> Any:
        return v or None  # Docker Compose passes a variable nobody set as an empty string

    @field_validator("model_input_price", "model_output_price", mode="before")
    @classmethod
    def _empty_is_free(cls, v: Any) -> Any:
        return v or 0.0

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.app_env == "production" and self.dev_seed_users:
            raise ValueError("dev_seed_users must be false when APP_ENV=production")
        if self.app_env == "production":
            for name in ("public_base_url", "web_base_url"):
                if not getattr(self, name).startswith("https://"):
                    raise ValueError(f"{name} must be https when APP_ENV=production")
            for name in (
                "oidc_insecure_http_issuers",
                "git_insecure_http_hosts",
                "integrations_insecure_http_hosts",
            ):
                if getattr(self, name):
                    raise ValueError(f"{name} must be empty when APP_ENV=production")
        from urllib.parse import urlparse

        if not self.data_dir_shared and self.storage_backend != "s3":
            raise ValueError("DATA_DIR_SHARED=false needs STORAGE_BACKEND=s3")
        if self.storage_backend == "s3" and not self.storage_s3_bucket:
            raise ValueError("storage_s3_bucket is required when STORAGE_BACKEND=s3")
        if self.app_env == "production":
            for name in ("storage_s3_endpoint_url", "storage_vault_url"):
                target = urlparse(getattr(self, name) or "https://unset")
                if target.scheme != "https" and target.hostname not in self.storage_s3_http_hosts:
                    raise ValueError(
                        f"{name} must be https when APP_ENV=production, unless its host is listed in "
                        "storage_s3_http_hosts"
                    )
        if self.knowledge_backend == "trustgraph":
            url = urlparse(self.knowledge_trustgraph_url)
            if url.scheme not in ("http", "https") or not url.hostname:
                raise ValueError("knowledge_trustgraph_url must be an http(s) URL")
            if (
                self.app_env == "production"
                and url.scheme == "http"
                and url.hostname not in self.knowledge_trustgraph_http_hosts
            ):
                raise ValueError(
                    "knowledge_trustgraph_url must be https when APP_ENV=production, unless its host "
                    "is listed in knowledge_trustgraph_http_hosts"
                )
        return self

    @property
    def objects_dir(self) -> Path:
        return self.data_dir / "objects"

    @property
    def workspaces_dir(self) -> Path:
        return self.workspaces_root

    @property
    def staging_dir(self) -> Path:
        return self.data_dir / "staging"


@lru_cache
def get_settings() -> Settings:
    # A directory with one file per setting or secret (see core.secrets). Variables win over it.
    return Settings(_secrets_dir=os.environ.get("SECRETS_DIR") or None)
