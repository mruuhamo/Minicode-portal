"""python -m minicode.speechfake [--engine canned|whisper] [--port 7072] [--model small] [--min-polls 1]"""

from __future__ import annotations

import argparse
import logging
import os

from minicode.speechfake.server import CannedEngine, Engine, FakeSpeechService, SpeechFakeServer


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m minicode.speechfake", description="Local fake of the Azure AI Speech batch API")
    p.add_argument("--engine", choices=["canned", "whisper"], default=os.environ.get("LOCAL_SPEECH_ENGINE", "canned"))
    p.add_argument("--host", default="127.0.0.1", help="keep it on localhost: whisper mode reads local files")
    p.add_argument("--port", type=int, default=int(os.environ.get("LOCAL_SPEECH_PORT", 7072)))
    p.add_argument("--model", help="whisper model size (overrides WHISPER_MODEL, default small)")
    p.add_argument("--min-polls", type=int, default=1, help="status polls a finished job still reports Running")
    p.add_argument("--fail-match", help="canned: regex on displayName that makes the job fail")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    log_format = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format=log_format)

    engine: Engine
    if args.engine == "whisper":
        from minicode.speechfake.whisper import WhisperEngine, WhisperSettings

        settings = WhisperSettings.from_env()
        if args.model:
            settings = WhisperSettings(**{**settings.__dict__, "model": args.model})
        engine = WhisperEngine(settings)
        detail = f"whisper model={settings.model} device={settings.device} compute={settings.compute_type}"
    else:
        engine = CannedEngine(fail_match=args.fail_match)
        detail = "canned transcripts"

    server = SpeechFakeServer(FakeSpeechService(engine, min_polls=args.min_polls), host=args.host, port=args.port)
    print(f"Speech fake ({detail}) on {server.url}  ->  set AI_SERVICES_ENDPOINT={server.url}", flush=True)
    try:
        server.httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
