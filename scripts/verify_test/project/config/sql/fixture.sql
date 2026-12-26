-- Loads once, into an empty disposable database only.
BEGIN;
DO $$
BEGIN
    IF current_database() <> 'verification'
       OR current_setting('moopa.disposable', true) IS DISTINCT FROM 'on'
       OR EXISTS (SELECT FROM note) THEN
        RAISE EXCEPTION 'Expected an empty disposable database';
    END IF;
END $$;
CREATE FUNCTION fixture(text) RETURNS uuid LANGUAGE sql IMMUTABLE AS 'SELECT md5($1)::uuid';
INSERT INTO moo_role(id, name) VALUES (fixture('writers'), 'Writers');
INSERT INTO moo_profile(id, email, full_name, can_login, app_name) VALUES
    (fixture('writer'), 'writer@example.com', 'Test Writer', true, 'hub'),
    (fixture('reader'), 'reader@example.com', 'Test Reader', true, 'hub'),
    (fixture('driver'), 'driver@example.com', 'Test Driver', true, 'field');
INSERT INTO moo_profile_roles(primary_id, foreign_id) VALUES (fixture('writer'), fixture('writers'));
INSERT INTO moo_route_roles(primary_id, foreign_id)
SELECT id, fixture('writers') FROM moo_route WHERE app_name = 'hub' AND url = '/notes';
INSERT INTO moo_route_permission(route_id, role_id, is_granted)
SELECT primary_id, foreign_id, true FROM moo_route_roles WHERE foreign_id = fixture('writers');
INSERT INTO note(id, title, body) VALUES
    (fixture('first'), 'First', 'Original'), (fixture('second'), 'Second', 'Original');
INSERT INTO note_comment(id, note_id, body) VALUES (fixture('comment'), fixture('first'), 'Kept');
COMMIT;
