-- Read under authorized DB audit supervision; stage the output outside recovered PGDATA.
SELECT jsonb_build_object(
  'id',a.id,'time',a.occurred_at,'actor',a.actor,'action',a.action,'subject_id',a.user_id,
  'grant_id',a.grant_id,'restore_at',a.reset_at,'issuer',g.issuer,'proof_sha256',r.proof_sha256
) FROM saures_pilot.pilot_break_glass_audit a
LEFT JOIN saures_pilot.pilot_break_glass_grants g ON g.id=a.grant_id
JOIN saures_pilot.pilot_break_glass_reviews r ON r.reset_at=a.reset_at AND r.user_id=a.user_id
ORDER BY a.id;
