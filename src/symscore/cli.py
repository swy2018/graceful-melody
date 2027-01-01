"""Command-line interface for Graceful Melody."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.jianpu_omr import run_jianpu_omr
from symscore.musescore import convert_with_musescore, find_musescore, open_in_musescore
from symscore.omr import detect_engines, run_omr
from symscore.ops import (
    convert_clef,
    inspect_score,
    merge_parts,
    normalize_markings,
    split_score,
    transpose_score,
)
from symscore.pdf_prep import audit_pdf
from symscore.pdf_prep import parse_pages as _parse_page_spec


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="symscore",
        description="Graceful Melody — Orchestral MusicXML split/merge/transpose, Jianpu, OMR & MuseScore 4 bridge",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_env = sub.add_parser("doctor", help="Check detected OMR engines and MuseScore 4 installation")
    _ = p_env

    p_ins = sub.add_parser("inspect", help="Inspect & validate a MusicXML (.musicxml/.mxl) score")
    p_ins.add_argument("input", type=Path)

    p_pdf = sub.add_parser("audit-pdf", help="Audit a PDF score (vector/scan, skip cover/blank pages)")
    p_pdf.add_argument("input", type=Path)
    p_pdf.add_argument("--max-pages", type=int, default=None)

    p_spl = sub.add_parser("split", help="Split a Full Score into individual MuseScore-ready parts")
    p_spl.add_argument("input", type=Path)
    p_spl.add_argument("-o", "--output-dir", type=Path, required=True)
    p_spl.add_argument("--parts", nargs="*", default=None, help="Filter part IDs or names")
    p_spl.add_argument("--split-divisi", action="store_true", help="Split divisi voices on single staves")
    p_spl.add_argument("--no-multirest", action="store_true")
    p_spl.add_argument("--mscz", action="store_true", help="Also convert split parts to .mscz via MS4")

    p_mrg = sub.add_parser("merge", help="Merge individual part MusicXMLs into an orchestral Full Score")
    p_mrg.add_argument("inputs", nargs="+", type=Path)
    p_mrg.add_argument("-o", "--output", type=Path, required=True)
    p_mrg.add_argument("--title", default=None)
    p_mrg.add_argument("--keep-cues", action="store_true")
    p_mrg.add_argument("--no-sort", action="store_true")
    p_mrg.add_argument("--mode", choices=("written", "concert"), default="written")

    p_tr = sub.add_parser("transpose", help="Transpose a score (whole or bar range) by interval (e.g. M2, -m3, P8, 12)")
    p_tr.add_argument("input", type=Path)
    p_tr.add_argument("interval", help="Interval like M2, -m3, P5, P8, or semitones like 2, -3, 12")
    p_tr.add_argument("-o", "--output", type=Path, required=True)
    p_tr.add_argument("--parts", nargs="*", default=None)
    p_tr.add_argument("--bars", default=None, help="Optional 1-based measure range, e.g. 11-14")

    p_cl = sub.add_parser("clef", help="Convert score clef (treble/alto/tenor/bass/treble_8va/treble_8vb) preserving pitch")
    p_cl.add_argument("input", type=Path)
    p_cl.add_argument("target_clef", choices=("treble", "alto", "tenor", "bass", "treble_8va", "treble_8vb"))
    p_cl.add_argument("-o", "--output", type=Path, required=True)
    p_cl.add_argument("--octave-shift", type=int, default=0, help="Optional octave shift (-2..+2)")
    p_cl.add_argument("--parts", nargs="*", default=None)
    p_cl.add_argument("--bars", default=None, help="Optional 1-based measure range for local clef change")

    p_mk = sub.add_parser("markings", help="Annotate or normalize DE/FR/IT/RU orchestral markings")
    p_mk.add_argument("input", type=Path)
    p_mk.add_argument("-o", "--output", type=Path, required=True)
    p_mk.add_argument("--mode", choices=("annotate_zh", "canonical"), default="annotate_zh")

    p_jp = sub.add_parser("to-jianpu", help="Convert MusicXML part to Jianpu text & SVG")
    p_jp.add_argument("input", type=Path)
    p_jp.add_argument("--mode", choices=("movable", "fixed"), default="movable")
    p_jp.add_argument("--part-index", type=int, default=0)
    p_jp.add_argument("--svg", type=Path, default=None)

    p_fjp = sub.add_parser("from-jianpu", help="Convert Jianpu text file to MusicXML 4.0")
    p_fjp.add_argument("input", type=Path)
    p_fjp.add_argument("-o", "--output", type=Path, required=True)
    p_fjp.add_argument("--part-name", default="Violin I")

    p_omr = sub.add_parser("omr", help="Run staff OMR on a PDF or image score with validation")
    p_omr.add_argument("input", type=Path)
    p_omr.add_argument("-o", "--output-dir", type=Path, required=True)
    p_omr.add_argument("--engine", choices=("auto", "audiveris", "homr", "dual"), default="auto")
    p_omr.add_argument("--pages", default=None, help="1-based page spec, e.g. 1-2 or 1,3")
    p_omr.add_argument("--clean-pencil", action="store_true")
    p_omr.add_argument("--mscz", action="store_true")

    p_jomr = sub.add_parser("omr-jianpu", help="Run Jianpu (numbered notation) OMR on an image or PDF")
    p_jomr.add_argument("input", type=Path)
    p_jomr.add_argument("-o", "--output", type=Path, required=True)
    p_jomr.add_argument("--pages", default=None)
    p_jomr.add_argument("--part-name", default="Violin I")

    p_ms = sub.add_parser("open-ms4", help="Open a MusicXML/MSCZ file directly in MuseScore 4")
    p_ms.add_argument("input", type=Path)

    p_ui = sub.add_parser("ui", help="Launch local web workbench UI")
    p_ui.add_argument("--host", default="127.0.0.1")
    p_ui.add_argument("--port", type=int, default=8765)
    p_ui.add_argument("--open-browser", action="store_true",
                      help="Open the local workbench after the server starts listening")

    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["transpose"]:
        # argparse treats -m3 as an option. Music21 also accepts m-3.
        arguments = [re.sub(r"^-([mMPAd]+)([1-9][0-9]*)$", r"\1-\2", arg) for arg in arguments]
    args = parser.parse_args(arguments)

    output = getattr(args, "output", None) or getattr(args, "svg", None)
    if output is not None:
        inputs = args.inputs if args.cmd == "merge" else [args.input]
        for source in inputs:
            if source.resolve() == output.resolve() or (
                source.exists() and output.exists() and source.samefile(output)
            ):
                parser.error("Choose a different output file to preserve the original score.")
    if args.cmd == "audit-pdf" and args.max_pages is not None and args.max_pages < 1:
        parser.error("--max-pages must be positive")

    if args.cmd == "doctor":
        print(json.dumps(detect_engines().to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "inspect":
        rep = inspect_score(args.input)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["valid"] else 1

    if args.cmd == "audit-pdf":
        aud = audit_pdf(args.input, max_pages=args.max_pages)
        print(json.dumps(aud.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "split":
        if args.mscz and find_musescore() is None:
            parser.error("MuseScore is required for --mscz")
        res = split_score(
            args.input,
            args.output_dir,
            part_filter=args.parts,
            split_divisi_voices=args.split_divisi,
            add_multimeasure_rests=not args.no_multirest,
        )
        out = []
        for item in res:
            entry = {
                "part_id": item.part_id,
                "part_name": item.part_name,
                "output_path": str(item.output_path),
                "measure_count": item.measure_count,
                "multimeasure_rest_groups": item.multimeasure_rest_groups,
            }
            if args.mscz and find_musescore() is not None:
                mscz = convert_with_musescore(item.output_path, item.output_path.with_suffix(".mscz"))
                entry["mscz_path"] = str(mscz)
            out.append(entry)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "merge":
        _, meta = merge_parts(
            args.inputs,
            args.output,
            title=args.title,
            strip_cues=not args.keep_cues,
            orchestral_sort=not args.no_sort,
            score_mode=args.mode,
        )
        print(json.dumps({"output": str(args.output), **meta}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "transpose":
        transpose_score(
            args.input,
            args.interval,
            args.output,
            target_parts=args.parts,
            measure_range=args.bars,
        )
        rep = inspect_score(args.output)
        print(
            json.dumps(
                {
                    "output": str(args.output),
                    "bars": args.bars or "all",
                    "valid": rep["valid"],
                    "errors": rep["error_count"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.cmd == "clef":
        _, meta = convert_clef(
            args.input,
            args.target_clef,
            args.output,
            target_parts=args.parts,
            octave_shift=args.octave_shift,
            measure_range=args.bars,
        )
        rep = inspect_score(args.output)
        print(
            json.dumps(
                {"output": str(args.output), **meta, "valid": rep["valid"], "errors": rep["error_count"]},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.cmd == "markings":
        _, changes = normalize_markings(args.input, args.output, mode=args.mode)
        print(json.dumps({"output": str(args.output), "changes": changes}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "to-jianpu":
        jp = musicxml_to_jianpu(args.input, mode=args.mode, part_index=args.part_index)
        print(jp.to_text())
        if args.svg:
            args.svg.write_text(jp.to_svg(), encoding="utf-8")
        return 0

    if args.cmd == "from-jianpu":
        txt = args.input.read_text(encoding="utf-8")
        jianpu_to_musicxml(txt, part_name=args.part_name, output_path=args.output)
        rep = inspect_score(args.output)
        print(json.dumps({"output": str(args.output), "valid": rep["valid"]}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "omr":
        res = run_omr(
            args.input,
            args.output_dir,
            engine=args.engine,
            pages=_parse_page_spec(args.pages),
            clean_pencil_noise=args.clean_pencil,
            export_mscz=args.mscz,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "omr-jianpu":
        res = run_jianpu_omr(
            args.input,
            args.output,
            pages=_parse_page_spec(args.pages),
            part_name=args.part_name,
        )
        print(
            json.dumps(
                {k: v for k, v in res.items() if k != "musicxml"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.cmd == "open-ms4":
        print(json.dumps(open_in_musescore(args.input), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "ui":
        import uvicorn

        if not 0 <= args.port <= 65535:
            parser.error("--port must be between 0 and 65535")
        if not args.open_browser:
            uvicorn.run("symscore.web.app:app", host=args.host, port=args.port, reload=False)
            return 0
        if args.host not in ("127.0.0.1", "localhost", "::1"):
            parser.error("--open-browser requires a loopback address")
        import webbrowser
        from threading import Thread

        from symscore import __version__

        class WorkbenchServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                if self.should_exit or not self.started:
                    return
                address, port, *_ = self.servers[0].sockets[0].getsockname()
                host = f"[{address}]" if ":" in address else address
                url = f"http://{host}:{port}/"
                print(f"Graceful Melody v{__version__}  {url}", flush=True)
                Thread(target=webbrowser.open, args=(url,), daemon=True).start()

        server = WorkbenchServer(uvicorn.Config("symscore.web.app:app", host=args.host, port=args.port))
        server.run()
        return 0 if server.started else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
