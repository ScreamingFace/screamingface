"""``screamingface-engine`` console entrypoint — one image, three modes plus admin.

    screamingface-engine serve    # the control plane: mint tokens, bridge WS, schedule Runner Jobs
    screamingface-engine run      # one url4 evaluation, streamed to NATS, then exit
    screamingface-engine worker   # claim runs from the durable queue, supervise each as a child
    screamingface-engine admin purge-legacy-streams [--dry-run]   # one-shot rollout step
    screamingface-engine admin check-publication --endpoints FILE [--print-checksum]

WHY one artifact with a mode argument rather than two images: the two halves already shared
their whole wire vocabulary (`job_env`, `subjects`, the JetStream binding), and keeping them in
separate distributions meant maintaining hand-synced duplicates of all three plus contract tests
whose only job was to catch the copies drifting. The run mode's dependencies are a strict subset
of the serving mode's, so merging cost no new dependency — only the serving-side packages now
sitting unused on a Job's disk. The worker mode (OME-1089) is the third mode: it imports the
serving half and the queue, and spawns the run as a child process rather than importing it.

INVARIANT: the mode is chosen by ARGV, never sniffed from the environment.
The worker pool's Deployment pins `["screamingface-engine", "worker"]` and the run
mode is entered by the worker's child processes, so a pod that is missing its env fails
loudly at boot instead of silently booting a web server that nothing will ever dial.

``serve`` is the default when no subcommand is given, which is what keeps the
image's ``CMD ["screamingface-engine"]`` and the chart's
``command: [screamingface-engine]`` working unchanged.
"""

import argparse
import socket
import sys
from types import FrameType

from screamingface_engine.logs import configure as configure_logging

_PORT = 9108


def _run_server(app: str, *, factory: bool, host: str, port: int) -> None:
    """Run one App under uvicorn, with the chat drain started by the stop signal.

    FEATURE: POST /v1/chat/completions (prd/chat-completion.md CC-S37).

    WHY a server subclass and not a shutdown hook of the App: uvicorn calls the lifespan shutdown
    only after each open request has ended, and a waiting chat request ends only when its run
    ends. So the drain must start at the stop signal itself. The arguments are those of
    `uvicorn.run`, and each other setting keeps the uvicorn default (the WS ping defaults are
    load-bearing: see `_serve`).
    """
    import uvicorn  # WHY: lazy — cold-start discipline, and unit tests never reach a real server
    from uvicorn.config import STARTUP_FAILURE

    from screamingface_engine.rest.chat_drain import request_all_drains
    from screamingface_engine.rest.closing_protocol import engine_protocol

    class _DrainingServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            # WHY here: `serve` loads the config just before, so this is the pinned parser's own
            # protocol; the Engine's adds the close a stalled prepared input PUT ends with.
            self.config.http_protocol_class = engine_protocol(self.config.http_protocol_class)
            await super().startup(sockets)

        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            # INVARIANT: the drain is requested first, then uvicorn does its normal shutdown. This
            # runs as a signal handler, not on the event loop; `ChatDrain.request` is safe there.
            # An error of the drain must not stop the shutdown, so uvicorn's handler always runs.
            try:
                request_all_drains()
            finally:
                super().handle_exit(sig, frame)

    # WHY the pinned parser (C16, OME-2067): the root request-target limit is qualified for
    # httptools only. `auto` would fall back to h11 without a word when httptools is missing; the
    # pin fails the start with ModuleNotFoundError instead.
    server = _DrainingServer(
        uvicorn.Config(app, factory=factory, host=host, port=port, http="httptools")
    )
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    # WHY: the same exit code as `uvicorn.run` for a server that did not start.
    if not server.started:
        sys.exit(STARTUP_FAILURE)


def _serve() -> None:
    """Serve the env-wired control plane with uvicorn."""
    # INVARIANT: the deployed entrypoint serves the ENV-WIRED factory. The bare `create_app` is
    # the dependency-injected one tests use — calling it here would build
    # stream=None/job_runner=None and skip `_require_prod_secret`, i.e. an App that cannot stream,
    # cannot schedule, and would boot on the insecure default secret.
    #
    # INVARIANT: _PORT here IS the chart's `containerPort` (deploy/helm/templates/deployment.yaml),
    # and it is hardcoded on BOTH sides on purpose. This path reads no port from the environment,
    # so a chart value for it could only ever point the probes and the Service's `targetPort` at a
    # port nothing listens on — which is exactly what `config.port` did before it was removed.
    # Changing this means changing the containerPort in the same commit.
    # INVARIANT (OME-890): uvicorn's WS ping defaults are LOAD-BEARING and deliberately not
    # overridden. `ws_ping_interval=20` / `ws_ping_timeout=20` are what close a partitioned or
    # sleeping peer's socket within ~40s, which is what fires `ConnectionRegistry.remove` and so
    # arms the orphan reaper. Disable or lengthen them and a dead client's run is detected only by
    # TCP retransmission timeout (~15-30 min), which silently reopens most of the spend the
    # reaper closed. Measured on uvicorn 0.52.1; re-check on a major bump.
    _run_server(
        "screamingface_engine.app:create_app_from_env", factory=True, host="0.0.0.0", port=_PORT
    )


def _serve_local(port: int = _PORT) -> None:
    """Serve the fused local-mode App — in-process runner, in-memory stream, loopback only.

    A sibling of :func:`_serve` rather than a flag on it: the two share only the word "serve".
    They resolve different factories, bind different addresses, and differ on whether the
    insecure default JWT secret is tolerated — a boolean parameter switching all of that would
    be a second function wearing the first one's name.

    `port` is the one thing local mode lets a caller choose that the deployed mode does not:
    FEATURE (OME-1620) — `screamingface up --engine-port N` starts this process as a child from
    the Engine's own environment and owns the stack's port plan, so it must be able to say
    which port this server binds. The default keeps a plain `serve --local` on 9108.
    """
    # INVARIANT: loopback only — see `local.LOCAL_HOST`. Local mode accepts the insecure default
    # JWT secret, so the bind address is the only thing keeping it unreachable.
    from screamingface_engine.local import LOCAL_HOST

    # INVARIANT: the WS ping defaults matter here too — see the note in `_serve` (OME-890).
    _run_server(
        "screamingface_engine.local:create_local_app", factory=True, host=LOCAL_HOST, port=port
    )


def _run(*, warm: bool = False) -> None:
    """Execute one url4 run from the Job's environment, then exit — or, `warm`, prepare first
    and read the run from the worker (uniform executor PRD 03)."""
    # WHY: lazy, and the reason the layering rule earns its keep — importing the run path must
    # not drag in FastAPI/uvicorn/kubernetes, and importing `serve` must not drag in the engine.
    from screamingface_engine.runner.main import main as run_main
    from screamingface_engine.runner.main import warm_main

    if warm:
        warm_main()
    else:
        run_main()


def _worker() -> None:
    """Claim runs from the durable queue and supervise each as a child process."""
    # WHY: lazy, like the other modes — the worker's import graph is the serving half's plus
    # the queue, and a mode that is not running must not pay for it.
    from screamingface_engine.worker.loop import run_worker

    run_worker()


def _purge_legacy_streams(*, dry_run: bool) -> None:
    """Delete the per-run streams of the former layout, printing each name (erd.md §10).

    The new App and worker do the same deletion at startup (owner decision 2026-09-27), so a
    rollout needs no manual step; this command is for a `--dry-run` preview, or a broker a
    lazy-path process (a child, a test harness) refused to declare the shared stream on.
    """
    import asyncio

    import nats

    from screamingface_engine.adapters.jetstream import purge_legacy_streams
    from screamingface_engine.config import Settings

    async def _purge() -> list[str]:
        settings = Settings()
        nc = await nats.connect(settings.nats_url)
        try:
            return await purge_legacy_streams(
                nc.jetstream(), dry_run=dry_run, run_queue_stream=settings.run_queue_stream
            )
        finally:
            await nc.close()

    names = asyncio.run(_purge())
    verb = "would delete" if dry_run else "deleted"
    for name in names:
        print(f"{verb} {name}")
    print(f"{verb} {len(names)} legacy stream(s)")


def _check_publication(endpoints: str, *, print_checksum: bool = False) -> None:
    """Refuse a Gateway configured target this world would publish (OME-1770).

    Run where an operator holds both files, before a rollout: the world config this process reads
    (`URL4_RUNNER_CONFIG`) and the Gateway's endpoints file. Exit 1 names each unsafe declaration;
    exit 2 means a file could not be read. Nothing printed quotes the endpoints file.

    ``print_checksum`` (OME-1770 review) makes the review the deployment step: stdout carries
    only the sha256 of the world file it reviewed, and only on success, so the chart's required
    `contentChecksum` comes out empty, and the render refuses, whenever the review fails. The
    findings and the summary then go to stderr.
    """
    import os
    import sys
    from pathlib import Path

    from screamingface_engine.world.config import WorldConfigError, read_world_file
    from screamingface_engine.world.publication import (
        PublicationReviewError,
        declared_targets,
        gateway_classifier_ids,
        gateway_target_ids,
        review_endpoint_routes,
    )

    try:
        document = Path(endpoints).read_text(encoding="utf-8")
        targets, classifiers = gateway_target_ids(document), gateway_classifier_ids(document)
        # One read: the checksum printed below is of the very bytes this review parsed.
        world_file = read_world_file(os.environ)
    except UnicodeDecodeError:
        print("check-publication: the endpoints file is not UTF-8", file=sys.stderr)
        sys.exit(2)
    except (OSError, PublicationReviewError, WorldConfigError) as exc:
        print(f"check-publication: {exc}", file=sys.stderr)
        sys.exit(2)
    world = world_file.config
    report = sys.stderr if print_checksum else sys.stdout
    problems = review_endpoint_routes(world, targets, classifiers=classifiers)
    for problem in problems:
        print(problem, file=report)
    print(
        f"{len(declared_targets(world, targets))} of {len(targets)} configured target(s) "
        f"declared in this world; {len(problems)} problem(s)",
        file=report,
    )
    if problems:
        sys.exit(1)
    if print_checksum:
        print(world_file.digest)


def _tcp_port(value: str) -> int:
    """Parse a port the way a user types it, refusing anything outside 1–65535 at the parser."""
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"port must be an integer, got {value!r}") from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"port must be between 1 and 65535, got {port}")
    return port


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="screamingface-engine",
        description="screamingface-engine — the control plane, or one url4 run.",
    )
    # WHY not `required=True`: bare `screamingface-engine` must keep meaning `serve`,
    # since that is the image CMD and the chart's Deployment command.
    # WHY a top-level default: bare `screamingface-engine` parses no subparser, so
    # `args.local` would not exist at all without one.
    # WHY `port=None` too: same reason — bare argv never reaches the serve subparser, and the
    # dispatch reads `args.port` to decide whether a port was asked for.
    parser.set_defaults(local=False, port=None)
    sub = parser.add_subparsers(dest="mode")
    serve_parser = sub.add_parser(
        "serve", help="serve the REST + WebSocket control plane (default)"
    )
    serve_parser.add_argument(
        "--local",
        action="store_true",
        help=(
            "run the whole protocol in one process — runs execute as asyncio tasks and frames "
            "travel an in-memory stream, so neither Kubernetes nor NATS is needed. Binds "
            "loopback only."
        ),
    )
    serve_parser.add_argument(
        "--port",
        type=_tcp_port,
        default=None,
        help=(
            f"with --local only: the loopback port to bind (default {_PORT}). The deployed "
            "serve keeps its fixed port, which is the chart's containerPort."
        ),
    )
    run_parser = sub.add_parser(
        "run", help="execute one url4 expression from the environment, then exit"
    )
    run_parser.add_argument(
        "--warm",
        action="store_true",
        help=(
            "warm child of the worker pool: prepare, signal READY on the control pipe, then "
            "read ONE run spec from stdin (not for direct use)"
        ),
    )
    sub.add_parser(
        "worker",
        help=(
            "claim runs from the durable run queue and supervise each as a child process "
            "(the fixed worker pool of OME-1086)"
        ),
    )
    admin = sub.add_parser("admin", help="one-shot operator commands")
    admin_sub = admin.add_subparsers(dest="admin_command", required=True)
    purge = admin_sub.add_parser(
        "purge-legacy-streams",
        help=(
            "delete every per-run stream (url4-cloud_<topic>) of the former layout; run it "
            "after draining and BEFORE starting this version"
        ),
    )
    purge.add_argument("--dry-run", action="store_true", help="list the streams, delete none")
    review = admin_sub.add_parser(
        "check-publication",
        help=(
            "refuse a Gateway configured-endpoint target this world declares without "
            "public_schema = false and web_search = false"
        ),
    )
    review.add_argument(
        "--endpoints", required=True, help="the Gateway's configured-endpoints TOML file"
    )
    review.add_argument(
        "--print-checksum",
        action="store_true",
        help=(
            "on success print only the reviewed world file's sha256, the chart's "
            "worldConfig.contentChecksum; findings go to stderr"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = _parser()
    args = parser.parse_args(argv)

    # BEFORE dispatch, and for every mode: a Job's logs are as load-bearing as the control
    # plane's, and neither `uvicorn.run` nor `run_main` configures anything for this package.
    configure_logging()

    if args.mode == "admin" and args.admin_command == "check-publication":
        _check_publication(args.endpoints, print_checksum=args.print_checksum)
    elif args.mode == "admin":
        _purge_legacy_streams(dry_run=args.dry_run)
    elif args.mode == "worker":
        _worker()
    elif args.mode == "run":
        _run(warm=args.warm)
    else:
        _dispatch_serve(parser, args)


def _dispatch_serve(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Pick the deployed or the local server, and let only the local one take a port."""
    if args.local:
        # WHY two calls and not `_serve_local(port=args.port or _PORT)`: with no flag given the
        # call stays exactly what it was, so the port is a caller's choice, never a parser
        # default restated here.
        if args.port is not None:
            _serve_local(port=args.port)
        else:
            _serve_local()
    elif args.port is not None:
        # INVARIANT: the deployed port is hardcoded on purpose (see `_serve`) — honouring the
        # flag here would move the server off the chart's containerPort and leave the probes
        # and the Service pointing at a port nothing listens on.
        parser.error("--port is accepted only with --local; the deployed serve port is fixed")
    else:
        _serve()
