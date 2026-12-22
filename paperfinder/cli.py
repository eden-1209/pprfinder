"""Exit codes: 0 ok, 1 no results, 2 bad input, 3 all sources failed."""
import argparse
import os
import sys
from pathlib import Path

from . import calibration, pipeline, report, viewer


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="paperfinder")
    g = p.add_mutually_exclusive_group(required=False)
    g.add_argument("--topic")
    g.add_argument("--topic-file")
    p.add_argument("--top", type=int, default=15)
    p.add_argument("--sources", default="arxiv,europepmc,crossref,doaj")
    p.add_argument("--json")
    p.add_argument("--max-age", type=int)  # None lets the topic text decide
    p.add_argument("--per-source", type=int, default=60)
    p.add_argument("--idle-timeout", type=int, default=1800)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--embedder", default="model2vec", choices=("model2vec", "tfidf"))
    p.add_argument("--email", default=os.environ.get("PAPERFINDER_EMAIL"))
    p.add_argument("--calibrate", action="store_true")
    for flag in ("oa-only", "resolve-pdf", "explain", "serve", "no-browser", "quiet"):
        p.add_argument(f"--{flag}", action="store_true")
    p.add_argument("--cache", action=argparse.BooleanOptionalAction, default=False)
    return p


def _api_keys() -> dict:
    return {name: os.environ.get(f"{name.upper()}_API_KEY")
            for name in ("openalex", "semanticscholar", "core")
            if os.environ.get(f"{name.upper()}_API_KEY")}


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.calibrate:
        print(calibration.run_calibration())
        return 0
    try:
        if args.topic is None and args.topic_file is None:
            raise ValueError("--topic or --topic-file is required")
        topic = args.topic if args.topic is not None else Path(args.topic_file).read_text("utf-8")
        if not topic.strip():
            raise ValueError("empty topic")
    except (OSError, ValueError) as e:
        print(f"bad input: {e}", file=sys.stderr)
        return 2
    try:
        opts = {k: v for k, v in vars(args).items()
                if k not in ("topic", "topic_file", "calibrate", "json", "serve",
                             "no_browser", "quiet", "explain")}
        opts["api_keys"] = _api_keys()
        result = pipeline.run(topic, **opts)
        if args.json:
            Path(args.json).write_text(report.to_json(result, args.explain), "utf-8")
        if not args.quiet:
            print(report.render_text(result))
        if result.sources_failed:
            return 3
        if not result.papers:
            return 1
        if args.serve:
            viewer.serve(result, not args.no_browser, args.idle_timeout)
    except NotImplementedError as e:
        print(f"not implemented yet: {e}", file=sys.stderr)
        return 70
    return 0


_VALUE_FLAGS = {"--topic", "--topic-file", "--top", "--sources", "--json", "--max-age",
                "--per-source", "--idle-timeout", "--seed", "--embedder", "--email"}


def dashboard_main(argv=None) -> int:
    """pprfinder: run a topic search and open the dashboard in the browser."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--calibrate" in args:
        return main(args)
    rest: list[str] = []
    positional: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in _VALUE_FLAGS and i + 1 < len(args):
            rest += [a, args[i + 1]]
            i += 2
            continue
        if a.startswith("-"):
            rest.append(a)
        else:
            positional.append(a)
        i += 1
    has_topic = "--topic" in rest or "--topic-file" in rest
    if not has_topic and positional:
        rest = ["--topic", " ".join(positional)] + rest
        has_topic = True
    if not has_topic:
        if sys.stdin.isatty():
            try:
                topic = input("Topic: ").strip()
            except EOFError:
                topic = ""
            if topic:
                rest = ["--topic", topic] + rest
    if "--topic" not in rest and "--topic-file" not in rest:
        print('usage: pprfinder "your topic summary"   (opens the dashboard)', file=sys.stderr)
        return 2
    if "--serve" not in rest:
        rest.append("--serve")
    return main(rest)


if __name__ == "__main__":
    raise SystemExit(main())
