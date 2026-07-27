"""Управление клиентами и агентами: /api/v1/admin.

Это операции агентства: завести клиента, задать ему параметры экономии, выдать агенту
ключ для `.env` бота. Доступ пока открыт — роли и вход появятся на этапе 9, до тех пор
сервер не должен смотреть наружу.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Agent, Client
from app.schemas_admin import AgentCreate, AgentOut, ClientCreate, ClientOut, ClientUpdate

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


def _get_client(client_id: int, db: Session) -> Client:
    """Клиент или 404 — чтобы не отвечать 500 на опечатку в адресе."""
    client = db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail=f"Клиент {client_id} не найден")
    return client


@router.post("/clients", status_code=status.HTTP_201_CREATED, response_model=ClientOut)
def create_client(data: ClientCreate, db: Session = Depends(get_db)) -> Client:
    """Завести клиента. Агенты добавляются отдельно, у клиента их может быть несколько."""
    client = Client(**data.model_dump())
    db.add(client)
    db.commit()
    db.refresh(client)
    return client


@router.get("/clients", response_model=list[ClientOut])
def list_clients(db: Session = Depends(get_db)) -> list[Client]:
    """Все клиенты с их агентами — то, из чего строится список в админке."""
    return db.query(Client).order_by(Client.name).all()


@router.get("/clients/{client_id}", response_model=ClientOut)
def get_client(client_id: int, db: Session = Depends(get_db)) -> Client:
    """Карточка клиента вместе с агентами и их ключами."""
    return _get_client(client_id, db)


@router.patch("/clients/{client_id}", response_model=ClientOut)
def update_client(client_id: int, data: ClientUpdate, db: Session = Depends(get_db)) -> Client:
    """Правка клиента, в том числе параметров экономии.

    Присланные поля перезаписываются, остальные не трогаются: форма параметров может
    слать только ставку, не зная про контакт и абонплату.
    """
    client = _get_client(client_id, db)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(client, field, value)
    db.commit()
    db.refresh(client)
    return client


@router.post(
    "/clients/{client_id}/agents",
    status_code=status.HTTP_201_CREATED,
    response_model=AgentOut,
)
def create_agent(client_id: int, data: AgentCreate, db: Session = Depends(get_db)) -> Agent:
    """Завести агента и выдать ключ.

    Ключ возвращается в ответе и остаётся видимым в карточке клиента: админу нужно
    вписать его в `.env` бота, а при потере — посмотреть снова.
    """
    _get_client(client_id, db)
    agent = Agent(client_id=client_id, **data.model_dump())
    db.add(agent)
    db.commit()
    db.refresh(agent)
    return agent


@router.get("/agents/{agent_id}", response_model=AgentOut)
def get_agent(agent_id: int, db: Session = Depends(get_db)) -> Agent:
    """Один агент — для страницы агента и проверки, дошли ли от него события."""
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail=f"Агент {agent_id} не найден")
    return agent
