"""Завести клиента с агентом и получить ключ, не поднимая сервер.

То же самое умеет `/api/v1/admin` (см. README), но скрипту не нужен запущенный uvicorn —
он работает с базой напрямую, поэтому удобен при первичной настройке и в консоли сервера.

    python scripts/create_agent.py --client "Вымпел" --agent "Консультант"
    python scripts/create_agent.py --list

Клиент с таким названием уже есть — агент добавится к нему, второй клиент не создастся.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import SessionLocal  # noqa: E402
from app.models import Agent, Client  # noqa: E402


def show_all() -> None:
    with SessionLocal() as db:
        clients = db.query(Client).order_by(Client.id).all()
        if not clients:
            print("Пока пусто.")
            return
        for client in clients:
            print(f"\n[{client.id}] {client.name}")
            for agent in client.agents:
                seen = agent.last_seen.strftime("%Y-%m-%d %H:%M") if agent.last_seen else "событий не было"
                print(f"    [{agent.id}] {agent.name} ({agent.platform})")
                print(f"         ключ: {agent.api_key}")
                print(f"         последнее событие: {seen}")


def create(client_name: str, agent_name: str, platform: str) -> None:
    with SessionLocal() as db:
        client = db.query(Client).filter(Client.name == client_name).one_or_none()
        if client is None:
            client = Client(name=client_name)
            db.add(client)
            db.flush()
            print(f"Создан клиент [{client.id}] {client.name}")
        else:
            print(f"Клиент уже есть: [{client.id}] {client.name}")

        agent = Agent(client_id=client.id, name=agent_name, platform=platform)
        db.add(agent)
        db.commit()

        print(f"Создан агент [{agent.id}] {agent.name}")
        print(f"\nAGENT_STATS_KEY={agent.api_key}\n")
        print("Впишите строку в .env бота вместе с AGENT_STATS_URL.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--client", help="название клиента")
    parser.add_argument("--agent", help="название агента")
    parser.add_argument("--platform", default="Telegram", help="платформа агента (по умолчанию Telegram)")
    parser.add_argument("--list", action="store_true", help="показать клиентов, агентов и ключи")
    args = parser.parse_args()

    if args.list:
        show_all()
        return
    if not args.client or not args.agent:
        parser.error("нужны --client и --agent (или --list)")
    create(args.client, args.agent, args.platform)


if __name__ == "__main__":
    main()
