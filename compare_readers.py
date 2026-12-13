"""
Which reader extracts EC8A sheets best: Gemma alone, or PaddleOCR + Gemma?

    python compare_readers.py data/irev --n 12

Runs both on the same real IReV sheets and scores each on what can be checked
without typing every sheet in by hand:
  * PU code read correctly (IReV says which unit each sheet belongs to)
  * party votes add up to the total valid votes written on the sheet
  * figures agree with the words column
  * speed
"""

import argparse
import asyncio
import csv
import json
import os
import time

from dotenv import load_dotenv

load_dotenv()

import vision  # noqa: E402


async def run_one(path: str, code: str, reader: str, sem: asyncio.Semaphore) -> dict:
    async with sem:
        with open(path, "rb") as f:
            data = f.read()
        t = time.time()
        r = await vision.read_sheet(data, reader=reader)
        dt = time.time() - t
    votes = r.get("votes") or {}
    valid = r.get("total_valid_votes")
    return {
        "code": code, "reader": reader, "ok": bool(r.get("ok")), "secs": round(dt, 1),
        "code_ok": r.get("pu_code") == code,
        "sum_ok": bool(votes) and valid is not None and sum(votes.values()) == valid,
        "words_ok": not r.get("words_mismatch"),
        "parties": len(votes), "votes": votes, "valid": valid, "read_code": r.get("pu_code"),
        "tampering": r.get("tampering_signs"),
    }


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--out", default="reader_comparison.json")
    args = ap.parse_args()
    with open(os.path.join(args.folder, "manifest.csv"), newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    step = max(1, len(rows) // args.n)
    sample = rows[::step][:args.n]               # spread across LGAs
    sem = asyncio.Semaphore(3)
    jobs = [run_one(os.path.join(args.folder, r["image_file"]), r["pu_code"], reader, sem)
            for r in sample for reader in ("gemma", "paddle+gemma")]
    results = await asyncio.gather(*jobs)

    for reader in ("gemma", "paddle+gemma"):
        mine = [r for r in results if r["reader"] == reader]
        n = len(mine) or 1
        print(f"\n{reader:>13}: read {sum(r['ok'] for r in mine)}/{len(mine)} · "
              f"PU code right {sum(r['code_ok'] for r in mine)}/{len(mine)} · "
              f"sums add up {sum(r['sum_ok'] for r in mine)}/{len(mine)} · "
              f"figures=words {sum(r['words_ok'] for r in mine)}/{len(mine)} · "
              f"avg {sum(r['secs'] for r in mine) / n:.1f}s")
    print("\nPer sheet (valid votes / parties read):")
    for r in sample:
        g = next(x for x in results if x["code"] == r["pu_code"] and x["reader"] == "gemma")
        p = next(x for x in results if x["code"] == r["pu_code"] and x["reader"] == "paddle+gemma")
        print(f"  {r['pu_code']}  gemma: {g['valid']}/{g['parties']} {'✓' if g['sum_ok'] else '✗'}   "
              f"paddle+gemma: {p['valid']}/{p['parties']} {'✓' if p['sum_ok'] else '✗'}"
              + ("   (votes differ)" if g["votes"] != p["votes"] else ""))
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=1)
    print(f"\nFull readings saved to {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
