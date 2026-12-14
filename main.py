"""Запуск агента.

    python main.py --check  — перевірити токен і показати скіли
    python main.py          — знайти свіжі проєкти за скілами і показати їх
"""
import argparse
import sys

from agent.config import Config
from agent.freelancer import FreelancerClient, FreelancerError


def skill_ids(fl: FreelancerClient, cfg: Config) -> list[int]:
    """Скіли з профілю плюс додаткові з .env."""
    me = fl.get_self()
    ids = {int(j["id"]) for j in me.get("jobs") or []}
    return sorted(ids | set(cfg.extra_skill_ids))


def check(fl: FreelancerClient) -> None:
    me = fl.get_self()
    jobs = me.get("jobs") or []
    print(f"OK: @{me.get('username')}, скілів у профілі: {len(jobs)}")
    for j in jobs:
        print(f"   {j['id']:>5}  {j.get('name')}")


def search(fl: FreelancerClient, cfg: Config) -> None:
    projects = fl.active_projects(skill_ids(fl, cfg))
    for p in projects:
        if cfg.project_type and p.type != cfg.project_type:
            continue
        if cfg.max_bids and p.bid_count > cfg.max_bids:
            continue
        if cfg.min_budget_usd and (p.budget_max_usd or 0) < cfg.min_budget_usd:
            continue
        print(f"{p.title}\n   {p.budget_text()} · ставок: {p.bid_count}\n   {p.url}\n")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # консоль Windows за замовчуванням не вміє емодзі та ₹
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Freelancer AI agent")
    parser.add_argument("--check", action="store_true", help="перевірити токен і показати скіли")
    args = parser.parse_args()

    cfg = Config()
    if missing := cfg.missing():
        sys.exit("Заповніть у .env: " + ", ".join(missing))
    fl = FreelancerClient(cfg.freelancer_token)
    try:
        check(fl) if args.check else search(fl, cfg)
    except FreelancerError as exc:
        sys.exit(f"Помилка: {exc}")


if __name__ == "__main__":
    main()
