-- The engine's session table, as it makes it, with one more thing. A request still running in a session that is being
-- signed out can save its own signed-in copy just before the session moves to its new id. It takes luck to time, so the
-- database does it here: whatever was last saved signed in is what a session moving to another id holds.
CREATE TABLE cf_session_data_rcfml (
    cfid VARCHAR(255) NOT NULL,
    app_name VARCHAR(255) NOT NULL,
    expires_at BIGINT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (cfid, app_name)
);
CREATE TABLE signed_in_copy (data TEXT NOT NULL);
CREATE TABLE late_saves (moved_at TIMESTAMPTZ NOT NULL DEFAULT now());

CREATE FUNCTION save_late() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.cfid <> OLD.cfid THEN
        SELECT data INTO STRICT NEW.data FROM signed_in_copy;
        INSERT INTO late_saves DEFAULT VALUES;
    ELSIF NEW.data LIKE '%probe-person%' THEN
        DELETE FROM signed_in_copy;
        INSERT INTO signed_in_copy VALUES (NEW.data);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER save_late BEFORE INSERT OR UPDATE ON cf_session_data_rcfml FOR EACH ROW EXECUTE FUNCTION save_late();
