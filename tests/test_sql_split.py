from app.core.sql_split import split_sql


def test_split_keeps_function_body_intact():
    script = """
    CREATE FUNCTION demo()
    RETURNS void
    LANGUAGE plpgsql
    AS $fn$
    BEGIN
        RAISE EXCEPTION 'нельзя; правда';
    END;
    $fn$;

    CREATE TABLE demo_table (id INT);
    """
    parts = split_sql(script)
    assert len(parts) == 2
    assert "RAISE EXCEPTION" in parts[0]
    assert parts[1].startswith("CREATE TABLE")
