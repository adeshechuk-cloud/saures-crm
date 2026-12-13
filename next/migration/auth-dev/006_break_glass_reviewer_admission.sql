BEGIN;

CREATE FUNCTION saures_pilot.enforce_break_glass_reviewer_admission()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $validate$
BEGIN
 IF NOT EXISTS (
   SELECT 1
   FROM saures_pilot.pilot_break_glass_reviews AS review
   JOIN pg_roles AS reviewer ON reviewer.rolname = review.reviewer
   JOIN pg_auth_members AS membership ON membership.member = reviewer.oid
   JOIN pg_roles AS reviewer_group ON reviewer_group.oid = membership.roleid
   WHERE review.reset_at = NEW.reset_at AND review.user_id = NEW.user_id
     AND reviewer.rolcanlogin AND reviewer_group.rolname = 'saures_auth_recovery_reviewer'
 ) THEN
   RAISE LOG 'Break Glass reviewer admission rejected actor=%', session_user;
   RAISE EXCEPTION 'Break Glass reviewer is no longer authorized';
 END IF;
 RETURN NEW;
END
$validate$;

REVOKE ALL ON FUNCTION saures_pilot.enforce_break_glass_reviewer_admission() FROM PUBLIC;

CREATE TRIGGER break_glass_reviewer_admission
 BEFORE UPDATE OF consumed_at ON saures_pilot.pilot_break_glass_grants
 FOR EACH ROW WHEN (OLD.consumed_at IS NULL AND NEW.consumed_at IS NOT NULL)
 EXECUTE FUNCTION saures_pilot.enforce_break_glass_reviewer_admission();

COMMIT;
