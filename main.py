"""Agent entry point.

    python main.py --check  - verify the token and list profile skills
    python main.py          - list new projects matching the skills (each one only once)
"""
import argparse
import sys

from agent.config import DATA_DIR, Config
from agent.freelancer import FreelancerClient, FreelancerError
from agent.storage import Storage


def skill_ids(fl: FreelancerClient, cfg: Config) -> list[int]:
    """Skills from the profile plus extra skill IDs from .env."""
    me = fl.get_self()
    ids = {int(j["id"]) for j in me.get("jobs") or []}
    return sorted(ids | set(cfg.extra_skill_ids))


def check(fl: FreelancerClient) -> None:
    me = fl.get_self()
    jobs = me.get("jobs") or []
    print(f"OK: @{me.get('username')}, profile skills: {len(jobs)}")
    for j in jobs:
        print(f"   {j['id']:>5}  {j.get('name')}")


def search(fl: FreelancerClient, cfg: Config, db: Storage) -> None:
    projects = fl.active_projects(skill_ids(fl, cfg))
    new = db.unseen(projects)  # skip projects shown before
    print(f"Found {len(projects)}, new: {len(new)}\n")
    for p in new:
        if cfg.project_type and p.type != cfg.project_type:
            continue
        if cfg.max_bids and p.bid_count > cfg.max_bids:
            continue
        if cfg.min_budget_usd and (p.budget_max_usd or 0) < cfg.min_budget_usd:
            continue
        print(f"{p.title}\n   {p.budget_text()} · bids: {p.bid_count}\n   {p.url}\n")
    db.mark_seen(new)  # remember them: next run will not show them again


def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # the Windows console can't print emoji and ₹ by default
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Freelancer AI agent")
    parser.add_argument("--check", action="store_true", help="verify the token and list profile skills")
    args = parser.parse_args()

    cfg = Config()
    if missing := cfg.missing():
        sys.exit("Please set in .env: " + ", ".join(missing))
    fl = FreelancerClient(cfg.freelancer_token)
    try:
        check(fl) if args.check else search(fl, cfg, Storage(DATA_DIR / "agent.db"))
    except FreelancerError as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
