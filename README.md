# booking-platform

[![CI](https://github.com/progmatios23/booking-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/progmatios23/booking-platform/actions/workflows/ci.yml)

Agenda HTTP em FastAPI + SQLite: disponibilidade por profissional, criação e
cancelamento de agendamento com detecção de conflito, sincronização opcional com
Google Calendar via OAuth2 e feed ICS como fallback. 71 testes com `TestClient`,
`respx` e SQLite real; a suíte roda sem token do Google.

## Problema

Agenda por horário parece simples até três detalhes aparecerem: fuso horário
(quem agenda pensa em 9h local, o banco precisa de UTC), duas pessoas clicando no
mesmo slot ao mesmo tempo e o calendário pessoal do profissional, que ninguém
lembra de olhar. Sem isso, o cliente recebe confirmação de um horário que já tem
dono.

Este projeto resolve o núcleo de agenda: calcula a grade a partir da janela de
trabalho no fuso do profissional, grava o horário em UTC, recusa sobreposição
dentro do banco e espelha o evento no Google Calendar quando há credencial —
com ICS para quando não há.

## Como funciona

```
POST /appointments (ISO com offset)
        │
        ▼
[Pydantic: starts_at aware]
        │
        ▼
[repository.create_appointment]
   ├─ valida dia útil, janela e grade de slots no fuso do profissional
   ├─ INSERT ... SELECT ... WHERE NOT EXISTS (sobreposição)   ← atômico
   └─ índice único parcial (profissional, início) para confirmados
        │
        ├── com GOOGLE_* → cria evento (GoogleCalendar) → google_sync_status
        └── sem GOOGLE_* → skipped, e GET /appointments/{id}.ics serve o evento
```

- **`app/repository.py`** — janela de atendimento, grade de slots, conflito e
  cancelamento. A checagem de sobreposição e a inserção vão na mesma instrução
  SQL; o índice único parcial cobre o mesmo horário exato como backstop.
- **`app/timeutil.py`** — banco em UTC sem tzinfo, borda em fuso IANA
  (`zoneinfo`), inclusive dias de 23 horas em horário de verão.
- **`app/schemas.py`** — contratos Pydantic; `starts_at` precisa ter offset
  explícito, fuso inválido retorna 422.
- **`app/google_calendar.py`** — refresh token do Google, criação e remoção de
  evento. Falha do Google não derruba o agendamento: a resposta volta com
  `google_sync_status=failed`.
- **`app/ics.py`** — RFC 5545: CRLF, dobra em 75 octetos, escape de `,;\\` e
  `UID` estável por agendamento.
- **`app/main.py`** — rotas, autenticação opcional de escrita (`X-Admin-Token`) e
  tratamento de 400/404/409/422.

## Rodar

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env && set -a && . ./.env && set +a
uvicorn app.main:create_app --factory --reload
```

Abre em `http://127.0.0.1:8000/docs`. O banco é criado no primeiro boot
(`booking.db`).

Fluxo mínimo:

```bash
# 1. profissional (09h-18h, slots de 30 min, America/Sao_Paulo)
curl -X POST localhost:8000/professionals \
  -H 'Content-Type: application/json' \
  -d '{"name":"Dra. Ana","timezone":"America/Sao_Paulo","work_start":"09:00","work_end":"18:00","slot_minutes":30}'

# 2. serviço de 60 minutos
curl -X POST localhost:8000/services \
  -H 'Content-Type: application/json' \
  -d '{"name":"Consulta","duration_minutes":60,"price_cents":25000}'

# 3. grade do dia (17 slots com serviço de 60 min em janela de 9h)
curl "localhost:8000/professionals/1/availability?date=2026-12-15&service_id=1"

# 4. agendamento
curl -X POST localhost:8000/appointments \
  -H 'Content-Type: application/json' \
  -d '{"professional_id":1,"service_id":1,"starts_at":"2026-12-15T09:00:00-03:00","customer_name":"Carlos Souza","customer_email":"carlos@example.com"}'

# 5. cancelamento e ICS
curl -X POST localhost:8000/appointments/<id>/cancel
curl -OJ localhost:8000/appointments/<id>.ics
curl -OJ localhost:8000/calendar/1.ics
```

## Endpoints

| Método | Rota | Uso |
| :--- | :--- | :--- |
| `GET` | `/health` | estado e se o Google está configurado |
| `GET` | `/professionals` | lista profissionais ativos |
| `POST` | `/professionals` | cria profissional (admin) |
| `GET` | `/services` | lista serviços ativos |
| `POST` | `/services` | cria serviço (admin) |
| `GET` | `/professionals/{id}/availability?date=&service_id=&timezone=` | slots do dia, com `available` |
| `POST` | `/appointments` | cria agendamento; 409 em conflito |
| `GET` | `/appointments/{id}?timezone=` | detalhe em UTC e no fuso pedido |
| `POST` | `/appointments/{id}/cancel` | cancela (idempotente) |
| `GET` | `/appointments/{id}.ics` | evento individual |
| `GET` | `/calendar/{professional_id}.ics` | feed dos próximos 200 confirmados |

`POST /professionals` e `POST /services` exigem `X-Admin-Token` apenas quando
`BOOKING_ADMIN_TOKEN` está definido. As rotas de cliente são abertas — coloque
rate limit e captcha na borda se expuser na internet.

Regras de horário aplicadas na criação:

- segunda a sexta (fim de semana retorna 422);
- dentro de `work_start`..`work_end` no fuso do profissional;
- início na grade de `slot_minutes` (9h15 com grade de 30 min retorna 422);
- serviço não pode terminar depois do fechamento;
- não atravessa meia-noite;
- horário no passado retorna 422, salvo `BOOKING_ALLOW_PAST=1`.

## Google Calendar

1. no Google Cloud Console, crie um projeto e ative a **Google Calendar API**;
2. crie credencial OAuth **Desktop** ou **Web**, pegue `client_id` e
   `client_secret`;
3. autorize uma vez com escopo
   `https://www.googleapis.com/auth/calendar.events` e guarde o `refresh_token`;
4. preencha `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` e,
   se não for a agenda principal, `GOOGLE_CALENDAR_ID`.

```bash
python - <<'PY'
from urllib.parse import urlencode
print("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
    "client_id": "SEU_CLIENT_ID",
    "redirect_uri": "http://localhost:8080",
    "response_type": "code",
    "scope": "https://www.googleapis.com/auth/calendar.events",
    "access_type": "offline",
    "prompt": "consent",
}))
PY
```

Este repositório não implementa a tela de autorização: ele consome um
`refresh_token` já emitido. Sem os três valores, a integração com o Google não
funciona — o agendamento continua funcionando e a resposta traz
`google_sync_status=skipped`.

Comportamento da sincronização:

| Situação | `google_sync_status` |
| :--- | :--- |
| evento criado | `synced` |
| Google recusou (token, quota, 5xx) | `failed`, agendamento mantido |
| sem credencial ou `GOOGLE_CALENDAR_SYNC=0` | `skipped` |
| cancelado e evento removido | `deleted` |
| cancelado e remoção falhou | `failed`, cancelamento mantido |

## Deploy

`vercel.json` já aponta `api/index.py` para `@vercel/python`:

```bash
npm i -g vercel
vercel --prod
```

Variáveis no painel da Vercel: `BOOKING_PUBLIC_BASE_URL` (URL de produção, usada
no `UID` do ICS), `GOOGLE_*` e `BOOKING_ADMIN_TOKEN`. O ICS precisa de URL
pública porque o `UID` inclui o host.

**Limitação importante:** função serverless tem disco efêmero. SQLite em `/tmp`
perde os dados entre execuções e réplicas. Para produção, aponte
`BOOKING_DATABASE_URL` para Postgres (o SQLAlchemy já suporta) ou Turso/libSQL; o
`vercel.json` é ponto de partida, não arquitetura final.

## Testes

```bash
pytest -q      # 71 testes
```

Cobrem: criação e listagem de profissional/serviço, admin token, grade de slots,
slot ocupado, serviço de 45 min no fechamento, fim de semana, exibição em UTC,
conflito exato e sobreposição parcial, horários adjacentes, profissional
diferente no mesmo horário, cancelamento liberando o slot, cancelamento
idempotente, passado, fora da grade, fora da janela, e-mail inválido, DST
(8/3/2026 em Nova York tem 23 horas), ICS (conteúdo, escape, dobra de 75 octetos,
status cancelado, feed) e Google Calendar com `respx` (criação, cache de token,
refresh recusado, falha 503 e remoção no cancelamento).

## Limitações

- **Sem credencial real, não há Google Calendar.** Os testes usam `respx`; o
  código não simula a API do Google.
- SQLite serializa escrita: a garantia de conflito vale para uma instância. Com
  Postgres, troque a instrução `INSERT ... WHERE NOT EXISTS` por
  `EXCLUDE USING gist` ou transação `SERIALIZABLE` — o índice único parcial não
  existe no Postgres como está.
- Um fuso e uma janela por profissional. Sem pausa de almoço, feriado, férias ou
  exceção de dia; bloqueie o dia inteiro via agendamento manual se precisar.
- Sem recorrência, lista de espera, pagamento, confirmação por e-mail ou lembrete.
- Sem autenticação de cliente: qualquer um com a URL pode listar serviços e criar
  agendamento. Não há rate limit embutido.
- ICS é polling: o cliente decide quando buscar. Convite por e-mail com `METHOD:
  REQUEST` não está implementado.
- Cancelamento não apaga o registro; mantém `status=cancelled` para auditoria.
- Datas sem offset são recusadas na criação (422), mas `GET` aceita qualquer
  `timezone` IANA válido.

## Estrutura

```
app/              config, db, models, repository, schemas, ics, google_calendar, main
api/index.py      entrada da Vercel
tests/            71 testes (TestClient + SQLite real + respx)
vercel.json       build pronto para @vercel/python
.env.example      placeholders, nenhum segredo
```

Licença MIT.
