from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.models.transaction import Transaction

HEADER = (
    "payment_id,order_id,customer_email,customer_name,amount,currency,"
    "payment_method,payment_status,failure_code,failure_description,attempt_number,created_at"
)


def _csv(*rows: str) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


def _upload(client: TestClient, text: str, *, preview: bool = True):
    return client.post(
        "/api/transactions/import",
        params={"preview": "true" if preview else "false"},
        files={"file": ("transactions.csv", text.encode("utf-8"), "text/csv")},
    )


def test_csv_preview_then_import_and_reimport_duplicates(
    client: TestClient, db_session: Session
) -> None:
    text = _csv(
        'pay_CSV001,order_CSV001,Alice@Example.Test,Alice Sharma,499.00,INR,Credit Card,captured,,,1,2026-12-10T10:00:00Z',
        'pay_CSV002,order_CSV002,bob@example.test,Bob,"1,299.50",INR,UPI,failed,GATEWAY_ERROR,Gateway timeout,1,2026-12-11T12:30:00Z',
        "pay_CSV003,order_CSV003,carol@example.test,,1500,INR,net-banking,Success,,,1,2026-12-12 09:15:00",
        "pay_CSV004,order_CSV004,deep@example.test,Deep,700,INR,wallet,failed,,,1,2026-12-12T10:00:00Z",
    )

    preview = _upload(client, text, preview=True)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["preview"] is True
    assert body["total_rows"] == 4
    assert body["valid_rows"] == 4
    assert body["imported_rows"] == 0
    assert body["invalid_rows"] == 0
    assert body["duplicate_rows"] == 0
    assert len(body["preview_rows"]) == 4

    first = body["preview_rows"][0]
    assert first["payment_id"] == "pay_CSV001"
    assert first["amount_paise"] == 49900
    assert first["payment_status"] == "succeeded"
    assert first["payment_method"] == "card"
    assert first["customer_email"] == "alice@example.test"

    second = body["preview_rows"][1]
    assert second["amount_paise"] == 129950
    assert second["payment_status"] == "failed"
    assert second["failure_category"] == "temporary_gateway_issue"

    third = body["preview_rows"][2]
    assert third["payment_status"] == "succeeded"
    assert third["payment_method"] == "netbanking"
    assert third["created_at"].startswith("2026-12-12T09:15:00")

    fourth = body["preview_rows"][3]
    assert fourth["failure_category"] == "unknown_failure"

    # Preview must not write anything.
    assert db_session.execute(select(func.count(Transaction.id))).scalar_one() == 0

    imported = _upload(client, text, preview=False)
    assert imported.status_code == 200, imported.text
    result = imported.json()
    assert result["imported_rows"] == 4
    assert result["valid_rows"] == 4
    assert result["preview_rows"] == []

    db_session.expire_all()
    txns = db_session.execute(select(Transaction).order_by(Transaction.payment_id)).scalars().all()
    assert len(txns) == 4
    assert all(t.source == "csv_import" for t in txns)
    assert all(t.is_synthetic is False for t in txns)
    by_id = {t.payment_id: t for t in txns}
    assert by_id["pay_CSV002"].failure_category == "temporary_gateway_issue"
    assert by_id["pay_CSV002"].failure_classified_at is not None
    assert by_id["pay_CSV004"].failure_category == "unknown_failure"
    assert by_id["pay_CSV004"].failure_classified_at is not None

    customers = db_session.execute(select(Customer)).scalars().all()
    assert {c.email for c in customers} == {
        "alice@example.test",
        "bob@example.test",
        "carol@example.test",
        "deep@example.test",
    }
    assert {c.name for c in customers} >= {"Alice Sharma", "Bob", "carol", "Deep"}

    # Re-importing the same file must not create duplicates.
    again = _upload(client, text, preview=False).json()
    assert again["imported_rows"] == 0
    assert again["valid_rows"] == 0
    assert again["duplicate_rows"] == 4
    assert all("already exists in the database" in d["reason"] for d in again["duplicates"])
    assert db_session.execute(select(func.count(Transaction.id))).scalar_one() == 4


def test_csv_duplicate_inside_file(client: TestClient, db_session: Session) -> None:
    text = _csv(
        "pay_DUP_A,order_DUP_A,a@example.test,A,100,INR,upi,succeeded,,,1,2026-12-10T10:00:00Z",
        "pay_DUP_B,order_DUP_B,b@example.test,B,200,INR,upi,succeeded,,,1,2026-12-10T10:00:00Z",
        "pay_DUP_A,order_DUP_C,c@example.test,C,300,INR,upi,succeeded,,,1,2026-12-10T10:00:00Z",
    )
    response = _upload(client, text, preview=False)
    assert response.status_code == 200
    body = response.json()
    assert body["total_rows"] == 3
    assert body["valid_rows"] == 2
    assert body["imported_rows"] == 2
    assert body["duplicate_rows"] == 1
    assert body["duplicates"][0]["row"] == 4
    assert body["duplicates"][0]["payment_id"] == "pay_DUP_A"
    assert "Duplicate payment_id in CSV" in body["duplicates"][0]["reason"]
    assert db_session.execute(select(func.count(Transaction.id))).scalar_one() == 2


def test_csv_malformed_rows_are_reported_not_silently_dropped(client: TestClient) -> None:
    text = _csv(
        "pay_OK001,order_OK001,ok@example.test,Okay Row,100.00,INR,upi,succeeded,,,1,2026-12-12T00:00:00Z",
        "pay_BADAMT1,order_BADAMT1,a@example.test,Bad Amount,abc,INR,upi,succeeded,,,1,2026-12-12T00:00:00Z",
        "pay_BADAMT2,order_BADAMT2,b@example.test,Negative,-5,INR,upi,succeeded,,,1,2026-12-12T00:00:00Z",
        "pay_BADAMT3,order_BADAMT3,c@example.test,Decimals,10.999,INR,upi,succeeded,,,1,2026-12-12T00:00:00Z",
        "pay_BADCUR,order_BADCUR,d@example.test,Dollar,10,USD,upi,succeeded,,,1,2026-12-12T00:00:00Z",
        "pay_BADSTAT,order_BADSTAT,e@example.test,Bad Status,10,INR,upi,weird,,,1,2026-12-12T00:00:00Z",
        "pay_BADMETH,order_BADMETH,f@example.test,Bad Method,10,INR,crypto,succeeded,,,1,2026-12-12T00:00:00Z",
        "pay_BADDATE,order_BADDATE,g@example.test,Bad Date,10,INR,upi,succeeded,,,1,yesterday",
        "pay_NOMAIL,order_NOMAIL,,No Mail,10,INR,upi,succeeded,,,1,2026-12-12T00:00:00Z",
        "pay_UNK001,order_UNK001,unk@example.test,Unknown Code,250.00,INR,upi,failed,SOME_NEW_CODE,,1,2026-12-12T00:00:00Z",
        "pay_BADFAIL,order_BADFAIL,badfail@example.test,Bad Fail,100,INR,upi,succeeded,GATEWAY_ERROR,,1,2026-12-12T00:00:00Z",
        "pay_BADROW,order_BADROW,rowcount@example.test,Row Count,100,INR,upi,succeeded",
    )
    response = _upload(client, text, preview=False)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["total_rows"] == 12
    assert body["valid_rows"] == 2
    assert body["imported_rows"] == 2
    assert body["invalid_rows"] == 10
    assert body["duplicate_rows"] == 0
    assert len(body["errors"]) == 10
    assert body["valid_rows"] + body["invalid_rows"] + body["duplicate_rows"] == body["total_rows"]

    errors_by_row = {error["row"]: error["message"] for error in body["errors"]}
    assert set(errors_by_row) == {3, 4, 5, 6, 7, 8, 9, 10, 12, 13}
    assert "amount" in errors_by_row[3].lower()
    assert "greater than 0" in errors_by_row[4]
    assert "more than 2 decimal places" in errors_by_row[5]
    assert "only INR" in errors_by_row[6]
    assert "Unsupported payment_status" in errors_by_row[7]
    assert "Unsupported payment_method" in errors_by_row[8]
    assert "created_at" in errors_by_row[9]
    assert "customer_email is required" in errors_by_row[10]
    assert "only allowed when payment_status is failed" in errors_by_row[12]
    assert "column(s)" in errors_by_row[13]


def test_csv_unknown_failure_code_is_classified_unknown(client: TestClient, db_session: Session) -> None:
    text = _csv(
        "pay_UNK002,order_UNK002,unk2@example.test,Unknown,250.00,INR,upi,failed,NEW_UNKNOWN_CODE,,1,2026-12-12T00:00:00Z"
    )
    body = _upload(client, text, preview=False).json()
    assert body["imported_rows"] == 1
    db_session.expire_all()
    txn = db_session.execute(
        select(Transaction).where(Transaction.payment_id == "pay_UNK002")
    ).scalar_one()
    assert txn.failure_code == "NEW_UNKNOWN_CODE"
    assert txn.failure_category == "unknown_failure"
    assert txn.failure_classified_at is not None


def test_csv_duplicate_against_existing_transaction(client: TestClient) -> None:
    created = client.post(
        "/api/transactions",
        json={
            "payment_id": "pay_EXIST001",
            "order_id": "order_EXIST001",
            "customer_email": "existing@example.test",
            "amount_paise": 15000,
            "payment_status": "succeeded",
            "payment_method": "upi",
        },
    )
    assert created.status_code == 201

    text = _csv(
        "pay_EXIST001,order_EXIST001,existing@example.test,Existing,150.00,INR,upi,succeeded,,,1,2026-12-12T00:00:00Z",
        "pay_NEW001,order_NEW001,new@example.test,New,150.00,INR,upi,succeeded,,,1,2026-12-12T00:00:00Z",
    )
    body = _upload(client, text, preview=False).json()
    assert body["valid_rows"] == 1
    assert body["imported_rows"] == 1
    assert body["duplicate_rows"] == 1
    assert body["duplicates"][0]["payment_id"] == "pay_EXIST001"


def test_csv_file_level_errors(client: TestClient) -> None:
    missing_column = "payment_id,order_id,customer_email,payment_status\npay_1,order_1,a@example.test,succeeded\n"
    res = _upload(client, missing_column)
    assert res.status_code == 400
    assert "Missing required column" in res.json()["detail"]
    assert "amount" in res.json()["detail"]

    empty = _upload(client, "   \n")
    assert empty.status_code == 400
    assert "empty" in empty.json()["detail"].lower()

    header_only = _upload(client, HEADER + "\n")
    assert header_only.status_code == 400
    assert "no data rows" in header_only.json()["detail"].lower()

    bad_encoding = client.post(
        "/api/transactions/import",
        params={"preview": "true"},
        files={"file": ("bad.csv", b"\xff\xfe\xfa\xfb", "text/csv")},
    )
    assert bad_encoding.status_code == 400
    assert "UTF-8" in bad_encoding.json()["detail"]

    duplicate_header = _upload(client, HEADER + ",amount\n" + "x" * 10)
    assert duplicate_header.status_code == 400
    assert "duplicate columns" in duplicate_header.json()["detail"].lower()

    huge = _upload(client, "payment_id\n" + "x" * (3 * 1024 * 1024))
    assert huge.status_code == 400
    assert "too large" in huge.json()["detail"].lower()
