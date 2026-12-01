"""API FastAPI da agenda: profissionais, disponibilidade, agendamento e ICS."""

from __future__ import annotations

import secrets
from datetime import date, datetime
from typing import Iterator

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import repository as repo
from .config import Settings
from .db import init_db, make_engine, make_session_factory
from .google_calendar import GoogleCalendar, GoogleCalendarError
from .ics import appointment_ics, calendar_ics
from .models import Appointment, Professional, Service
from .schemas import (
    AppointmentIn,
    AppointmentOut,
    AvailabilityOut,
    ProfessionalIn,
    ProfessionalOut,
    ServiceIn,
    ServiceOut,
    SlotOut,
)
from .timeutil import UTC, InvalidTimezone, load_timezone

ICS_MEDIA_TYPE = "text/calendar; charset=utf-8"


def create_app(
    settings: Settings | None = None,
    session_factory=None,
    engine=None,
) -> FastAPI:
    settings = settings or Settings.from_env()

    if session_factory is None:
        engine = engine or make_engine(settings.database_url)
        init_db(engine)
        session_factory = make_session_factory(engine)

    app = FastAPI(
        title="booking-platform",
        version="0.1.0",
        description="Agenda por profissional com Google Calendar opcional e ICS de fallback",
    )
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.google = None

    # -- dependencias -----------------------------------------------------
    def get_session(request: Request) -> Iterator[Session]:
        session = request.app.state.session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def require_admin(
        request: Request, x_admin_token: str | None = Header(default=None)
    ) -> None:
        expected = request.app.state.settings.admin_token
        if expected and not (
            x_admin_token and secrets.compare_digest(x_admin_token, expected)
        ):
            raise HTTPException(status_code=401, detail="X-Admin-Token invalido")

    # -- erros de dominio -------------------------------------------------
    @app.exception_handler(repo.NotFound)
    def _not_found(_request: Request, exc: repo.NotFound) -> Response:
        return _json_error(404, str(exc))

    @app.exception_handler(repo.Conflict)
    def _conflict(_request: Request, exc: repo.Conflict) -> Response:
        return _json_error(409, str(exc))

    @app.exception_handler(repo.ValidationError)
    def _invalid(_request: Request, exc: repo.ValidationError) -> Response:
        return _json_error(422, str(exc))

    @app.exception_handler(InvalidTimezone)
    def _timezone(_request: Request, exc: InvalidTimezone) -> Response:
        return _json_error(400, str(exc))

    # -- saude ------------------------------------------------------------
    @app.get("/health")
    def health() -> dict:
        return {
            "ok": True,
            "google_calendar": "configured" if settings.google_configured() else "off",
        }

    # -- catalogo ---------------------------------------------------------
    @app.get("/professionals", response_model=list[ProfessionalOut])
    def list_professionals(session: Session = Depends(get_session)):
        return [ProfessionalOut.from_model(item) for item in repo.list_professionals(session)]

    @app.post(
        "/professionals",
        response_model=ProfessionalOut,
        status_code=201,
        dependencies=[Depends(require_admin)],
    )
    def create_professional(payload: ProfessionalIn, session: Session = Depends(get_session)):
        professional = repo.create_professional(
            session,
            name=payload.name,
            timezone=payload.timezone,
            work_start=payload.work_start,
            work_end=payload.work_end,
            slot_minutes=payload.slot_minutes,
        )
        session.commit()
        return ProfessionalOut.from_model(professional)

    @app.get("/services", response_model=list[ServiceOut])
    def list_services(session: Session = Depends(get_session)):
        services = session.scalars(select(Service).where(Service.active.is_(True))).all()
        return [ServiceOut.from_model(item) for item in services]

    @app.post(
        "/services",
        response_model=ServiceOut,
        status_code=201,
        dependencies=[Depends(require_admin)],
    )
    def create_service(payload: ServiceIn, session: Session = Depends(get_session)):
        service = repo.create_service(
            session,
            name=payload.name,
            duration_minutes=payload.duration_minutes,
            price_cents=payload.price_cents,
        )
        session.commit()
        return ServiceOut.from_model(service)

    # -- disponibilidade --------------------------------------------------
    @app.get(
        "/professionals/{professional_id}/availability",
        response_model=AvailabilityOut,
    )
    def availability(
        professional_id: int,
        day: str = Query(alias="date", description="YYYY-MM-DD"),
        service_id: int | None = None,
        timezone: str | None = None,
        session: Session = Depends(get_session),
    ):
        professional = repo.get_professional(session, professional_id)
        service = repo.get_service(session, service_id) if service_id else None
        try:
            day_value = date.fromisoformat(day)
        except ValueError:
            raise HTTPException(status_code=422, detail="date precisa ser YYYY-MM-DD") from None

        slots = repo.day_slots(
            session,
            professional,
            day_value,
            service=service,
            allow_past=settings.allow_past,
            buffer_minutes=settings.slot_buffer_minutes,
        )
        tz_name = timezone or professional.timezone
        tz = load_timezone(tz_name)
        return AvailabilityOut(
            professional_id=professional.id,
            date=day_value,
            timezone=tz_name,
            service_id=service.id if service else None,
            slots=[
                SlotOut(
                    start_utc=slot.start,
                    end_utc=slot.end,
                    start_local=slot.start.astimezone(tz).isoformat(),
                    end_local=slot.end.astimezone(tz).isoformat(),
                    available=slot.available,
                )
                for slot in slots
            ],
        )

    # -- agendamentos -----------------------------------------------------
    @app.post("/appointments", response_model=AppointmentOut, status_code=201)
    def create_appointment(payload: AppointmentIn, request: Request, session: Session = Depends(get_session)):
        professional = repo.get_professional(session, payload.professional_id)
        service = repo.get_service(session, payload.service_id)

        appointment = repo.create_appointment(
            session,
            professional=professional,
            service=service,
            starts_at=payload.starts_at,
            customer_name=payload.customer_name,
            customer_email=payload.customer_email,
            customer_phone=payload.customer_phone,
            notes=payload.notes,
            allow_past=settings.allow_past,
            buffer_minutes=settings.slot_buffer_minutes,
        )
        session.commit()
        _sync_google_create(request.app, session, appointment, professional, service)
        session.commit()

        tz_name = payload.timezone or professional.timezone
        return AppointmentOut.from_model(appointment, tz_name)

    @app.get("/appointments/{appointment_id}.ics")
    def appointment_ics_route(appointment_id: str, session: Session = Depends(get_session)):
        appointment = repo.get_appointment(session, appointment_id)
        content = appointment_ics(
            appointment,
            appointment.professional,
            appointment.service,
            base_url=settings.public_base_url,
        )
        return Response(
            content=content,
            media_type=ICS_MEDIA_TYPE,
            headers={
                "Content-Disposition": f'attachment; filename="{appointment.id}.ics"'
            },
        )

    @app.get("/appointments/{appointment_id}", response_model=AppointmentOut)
    def get_appointment(
        appointment_id: str,
        timezone: str | None = None,
        session: Session = Depends(get_session),
    ):
        appointment = repo.get_appointment(session, appointment_id)
        tz_name = timezone or appointment.professional.timezone
        return AppointmentOut.from_model(appointment, tz_name)

    @app.post("/appointments/{appointment_id}/cancel", response_model=AppointmentOut)
    def cancel_appointment(
        appointment_id: str,
        request: Request,
        timezone: str | None = None,
        session: Session = Depends(get_session),
    ):
        appointment = repo.cancel_appointment(session, appointment_id)
        session.commit()
        _sync_google_delete(request.app, session, appointment)
        session.commit()
        tz_name = timezone or appointment.professional.timezone
        return AppointmentOut.from_model(appointment, tz_name)

    # -- feed ICS ---------------------------------------------------------
    @app.get("/calendar/{professional_id}.ics")
    def calendar_feed(professional_id: int, session: Session = Depends(get_session)):
        professional = repo.get_professional(session, professional_id)
        rows = session.execute(
            select(Appointment, Professional, Service)
            .join(Professional, Appointment.professional_id == Professional.id)
            .join(Service, Appointment.service_id == Service.id)
            .where(
                Appointment.professional_id == professional.id,
                Appointment.status == repo.STATUS_CONFIRMED,
                Appointment.starts_at >= datetime.now(UTC).replace(tzinfo=None),
            )
            .order_by(Appointment.starts_at)
            .limit(200)
        ).all()
        content = calendar_ics(
            [(row[0], row[1], row[2]) for row in rows],
            base_url=settings.public_base_url,
        )
        return Response(
            content=content,
            media_type=ICS_MEDIA_TYPE,
            headers={
                "Content-Disposition": (
                    f'attachment; filename="agenda-{professional.id}.ics"'
                )
            },
        )

    return app


def _json_error(status_code: int, detail: str) -> Response:
    return JSONResponse({"detail": detail}, status_code=status_code)


def _google_client(app: FastAPI) -> GoogleCalendar | None:
    settings: Settings = app.state.settings
    if not settings.google_sync or not settings.google_configured():
        return None
    if app.state.google is None:
        app.state.google = GoogleCalendar(settings)
    return app.state.google


def _sync_google_create(
    app: FastAPI,
    session: Session,
    appointment: Appointment,
    professional: Professional,
    service: Service,
) -> None:
    client = _google_client(app)
    if client is None:
        appointment.google_sync_status = "skipped"
        return
    try:
        appointment.google_event_id = client.create_event(appointment, professional, service)
        appointment.google_sync_status = "synced"
        appointment.google_sync_error = None
    except GoogleCalendarError as exc:
        appointment.google_sync_status = "failed"
        appointment.google_sync_error = str(exc)[:500]
    session.flush()


def _sync_google_delete(app: FastAPI, session: Session, appointment: Appointment) -> None:
    if not appointment.google_event_id:
        return
    client = _google_client(app)
    if client is None:
        return
    try:
        client.delete_event(appointment.google_event_id)
        appointment.google_sync_status = "deleted"
        appointment.google_sync_error = None
    except GoogleCalendarError as exc:
        appointment.google_sync_status = "failed"
        appointment.google_sync_error = str(exc)[:500]
    session.flush()



def run() -> None:  # pragma: no cover - entrada local
    import os

    import uvicorn

    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        reload=os.environ.get("BOOKING_RELOAD") == "1",
    )
