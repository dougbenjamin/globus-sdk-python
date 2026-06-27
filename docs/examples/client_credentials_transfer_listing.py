"""List paths on two Globus collections using client credentials auth.

Configuration may be supplied with command-line options or environment variables.
Command-line options take precedence over environment variables.

Required values:

* ``--client-id`` or ``GLOBUS_CLIENT_ID``
* ``--client-secret`` or ``GLOBUS_CLIENT_SECRET``
* ``--collection-a`` or ``GLOBUS_COLLECTION_A``
* ``--collection-b`` or ``GLOBUS_COLLECTION_B``

Optional path values default to ``/``:

* ``--path-a`` or ``GLOBUS_COLLECTION_A_PATH``
* ``--path-b`` or ``GLOBUS_COLLECTION_B_PATH``

Collection values may be collection UUIDs or collection names. UUIDs are used
as-is. Names are resolved with endpoint search; an exact display-name or
canonical-name match is preferred, otherwise the first search result is used.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from dataclasses import dataclass
from typing import Any

import globus_sdk


@dataclass(frozen=True)
class CollectionConfig:
    label: str
    value: str
    path: str


@dataclass(frozen=True)
class ResolvedCollection:
    label: str
    id: str
    name: str
    requested_value: str
    path: str


def option_or_env(args: argparse.Namespace, option_name: str, env_name: str) -> str | None:
    value = getattr(args, option_name)
    return value if value is not None else os.environ.get(env_name)


def require_value(value: str | None, description: str, parser: argparse.ArgumentParser) -> str:
    if value:
        return value
    parser.error(f"missing required {description}")


def is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def collection_display_name(document: dict[str, Any]) -> str:
    return document.get("display_name") or document.get("canonical_name") or "<unnamed>"


def resolve_collection(
    transfer_client: globus_sdk.TransferClient, config: CollectionConfig
) -> ResolvedCollection:
    if is_uuid(config.value):
        endpoint = transfer_client.get_endpoint(config.value)
        return ResolvedCollection(
            label=config.label,
            id=str(endpoint["id"]),
            name=collection_display_name(endpoint),
            requested_value=config.value,
            path=config.path,
        )

    matches = list(transfer_client.endpoint_search(config.value, limit=10))
    if not matches:
        raise LookupError(f"no collection found matching {config.value!r}")

    exact_match = next(
        (
            match
            for match in matches
            if config.value
            in {match.get("display_name"), match.get("canonical_name")}
        ),
        None,
    )
    selected = exact_match or matches[0]
    return ResolvedCollection(
        label=config.label,
        id=str(selected["id"]),
        name=collection_display_name(selected),
        requested_value=config.value,
        path=config.path,
    )


def print_success(message: str) -> None:
    print(f"SUCCESS: {message}")


def print_failure(message: str) -> None:
    print(f"FAILURE: {message}", file=sys.stderr)


def list_collection_path(
    transfer_client: globus_sdk.TransferClient, collection: ResolvedCollection
) -> bool:
    print(
        f"\nListing {collection.label}: {collection.name} "
        f"({collection.id}) path={collection.path!r}"
    )
    try:
        entries = transfer_client.operation_ls(collection.id, path=collection.path)
        for entry in entries:
            entry_type = entry.get("type", "unknown")
            entry_name = entry.get("name", "<unnamed>")
            print(f"  {entry_type:>6}  {entry_name}")
    except globus_sdk.TransferAPIError as err:
        if err.info.consent_required:
            scopes = ", ".join(err.info.consent_required.required_scopes)
            print_failure(
                f"authorization failed for {collection.label}; consent required for: {scopes}"
            )
        else:
            print_failure(
                f"path listing failed for {collection.label}: "
                f"{err.code} - {err.message}"
            )
        return False
    except globus_sdk.GlobusAPIError as err:
        print_failure(
            f"path listing failed for {collection.label}: {err.code} - {err.message}"
        )
        return False

    print_success(f"listed {collection.label}")
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Use Client Credentials Authentication to create a TransferClient, "
            "verify access to two collections, and list paths on each collection."
        )
    )
    parser.add_argument("--client-id", help="Globus Auth client ID. Env: GLOBUS_CLIENT_ID")
    parser.add_argument(
        "--client-secret", help="Globus Auth client secret. Env: GLOBUS_CLIENT_SECRET"
    )
    parser.add_argument(
        "--collection-a",
        help="First collection UUID or name. Env: GLOBUS_COLLECTION_A",
    )
    parser.add_argument(
        "--collection-b",
        help="Second collection UUID or name. Env: GLOBUS_COLLECTION_B",
    )
    parser.add_argument(
        "--path-a",
        help="Path to list on the first collection. Env: GLOBUS_COLLECTION_A_PATH",
    )
    parser.add_argument(
        "--path-b",
        help="Path to list on the second collection. Env: GLOBUS_COLLECTION_B_PATH",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    client_id = require_value(
        option_or_env(args, "client_id", "GLOBUS_CLIENT_ID"),
        "client ID (--client-id or GLOBUS_CLIENT_ID)",
        parser,
    )
    client_secret = require_value(
        option_or_env(args, "client_secret", "GLOBUS_CLIENT_SECRET"),
        "client secret (--client-secret or GLOBUS_CLIENT_SECRET)",
        parser,
    )
    collection_a = CollectionConfig(
        label="collection A",
        value=require_value(
            option_or_env(args, "collection_a", "GLOBUS_COLLECTION_A"),
            "first collection (--collection-a or GLOBUS_COLLECTION_A)",
            parser,
        ),
        path=option_or_env(args, "path_a", "GLOBUS_COLLECTION_A_PATH") or "/",
    )
    collection_b = CollectionConfig(
        label="collection B",
        value=require_value(
            option_or_env(args, "collection_b", "GLOBUS_COLLECTION_B"),
            "second collection (--collection-b or GLOBUS_COLLECTION_B)",
            parser,
        ),
        path=option_or_env(args, "path_b", "GLOBUS_COLLECTION_B_PATH") or "/",
    )

    try:
        confidential_client = globus_sdk.ConfidentialAppAuthClient(
            client_id=client_id, client_secret=client_secret
        )
        authorizer = globus_sdk.ClientCredentialsAuthorizer(
            confidential_client, globus_sdk.TransferClient.scopes.all
        )
        transfer_client = globus_sdk.TransferClient(authorizer=authorizer)
        transfer_client.endpoint_search(filter_scope="my-endpoints", limit=1)
    except globus_sdk.GlobusAPIError as err:
        print_failure(f"authentication failed: {err.code} - {err.message}")
        return 1

    print_success("authenticated and created a TransferClient")

    resolved_collections: list[ResolvedCollection] = []
    for collection_config in (collection_a, collection_b):
        try:
            resolved = resolve_collection(transfer_client, collection_config)
        except (LookupError, globus_sdk.GlobusAPIError) as err:
            print_failure(f"could not resolve {collection_config.label}: {err}")
            continue
        print_success(
            f"authorized to inspect {resolved.label}: "
            f"{resolved.name} ({resolved.id})"
        )
        resolved_collections.append(resolved)

    if len(resolved_collections) != 2:
        return 1

    results = [
        list_collection_path(transfer_client, collection)
        for collection in resolved_collections
    ]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
