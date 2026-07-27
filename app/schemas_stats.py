"""Схемы снимка статистики — контракт между сервером и страницами.

Поля в camelCase: этот ответ читает браузер, и вёрстка этапа 2 уже написана под
такие имена. Всё, что «только для агентства» (токены, себестоимость, лог ошибок,
ключ агента), объявлено необязательным — в кабинете клиента этих ключей в ответе
просто нет, роутер отдаёт снимок с `response_model_exclude_none`.
"""

from pydantic import BaseModel, ConfigDict, Field


class DayStats(BaseModel):
    """Одни сутки работы агента. Дни идут подряд, без пропусков."""

    model_config = ConfigDict(extra="forbid")

    date: str = Field(description="день в формате YYYY-MM-DD, местное время")
    ops: int = Field(description="обращений (разговоров) за день")
    messages: int = Field(description="сообщений в этих разговорах — по ним считаются средние")
    automated: int = Field(description="из них закрыто без человека")
    users: int = Field(description="уникальных пользователей за день")
    repeatUsers: int = Field(description="из них обращались больше одного раза")
    replySum: float = Field(description="сумма времени ответа модели, мс")
    waitSum: float = Field(description="сумма времени ожидания пользователем, мс")
    errors: int = Field(description="ошибок за день")
    goals: dict[str, int] = Field(
        default_factory=dict,
        description="достигнутые цели за день: имя цели → сколько раз (booking, cancel, ...)",
    )

    tokensIn: int | None = Field(default=None, description="только для агентства")
    tokensOut: int | None = Field(default=None, description="только для агентства")
    cost: float | None = Field(default=None, description="себестоимость, только для агентства")


class PeriodUsers(BaseModel):
    """Уникальные клиенты за период — честный distinct, а не сумма по дням."""

    model_config = ConfigDict(extra="forbid")

    users: int
    repeat: int = Field(description="из них обращались больше одного раза")


class ErrorEntry(BaseModel):
    """Строка лога ошибок. Только для агентства."""

    model_config = ConfigDict(extra="forbid")

    at: str = Field(description="местное время, ISO")
    msg: str


class AgentStats(BaseModel):
    """Агент со своей историей."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    platform: str
    clientId: str
    lastSeenMin: int | None = Field(default=None, description="минут с последнего события; нет — событий не было")
    days: list[DayStats]
    hours: list[int] = Field(description="распределение операций по 24 часам за весь период")
    periods: dict[str, PeriodUsers] = Field(description="ключи «1», «7», «30», «90» — глубина в днях")

    apiKey: str | None = Field(default=None, description="только для агентства")
    errorLog: list[ErrorEntry] | None = Field(default=None, description="только для агентства")


class ClientStats(BaseModel):
    """Клиент и параметры, по которым считается экономия."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    contact: str | None = None
    since: str | None = Field(default=None, description="дата подключения словами")
    hourlyRate: float = Field(description="ставка часа оператора")
    manualMin: int = Field(description="минут на одну операцию вручную")
    fee: float | None = Field(default=None, description="абонплата клиента агентству")
    agentIds: list[str]


class Snapshot(BaseModel):
    """Всё, что нужно странице для отрисовки: заменяет собой `mock-data.js`."""

    model_config = ConfigDict(extra="forbid")

    live: bool = Field(description="true — данные из базы; в демо без сервера страница ставит false")
    scope: str = Field(description="admin — со всеми внутренними метриками, client — без них")
    today: str = Field(description="последний день периода, YYYY-MM-DD")
    days: int = Field(description="глубина истории в днях")
    clients: dict[str, ClientStats]
    agents: dict[str, AgentStats]
    currentClientId: str | None = Field(default=None, description="чей кабинет открывать по умолчанию")
    offlineAfterMin: int = Field(description="сколько минут молчания считаем «нет связи»")
