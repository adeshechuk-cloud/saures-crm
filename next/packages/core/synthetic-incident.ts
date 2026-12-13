const nextState = {
  OPEN: 'TRIAGED',
  TRIAGED: 'CONTAINED',
  CONTAINED: 'RESOLVED',
  RESOLVED: 'REVIEWED',
  REVIEWED: null,
} as const;

type IncidentState = keyof typeof nextState;
type Incident = Readonly<{
  id: string;
  scope: string;
  state: IncidentState;
  version: number;
  evidence: readonly string[];
  responsePlan: string | null;
  resolution: string | null;
}>;

type IncidentAuthorization = Readonly<{
  actorId: string;
  scope: string;
  mayRespond: boolean;
  mayContain: boolean;
}>;

export function transitionSyntheticIncident(
  incident: Incident,
  authorization: IncidentAuthorization | null,
  command: Readonly<{
    expectedVersion: number;
    state: IncidentState;
    evidenceSha256?: string;
    responsePlan?: string;
    resolution?: string;
  }>,
) {
  if (!authorization?.actorId || !authorization.mayRespond || authorization.scope !== incident.scope
      || (command.state === 'CONTAINED' && !authorization.mayContain)) {
    throw new Error('Incident access denied');
  }
  if (incident.version !== command.expectedVersion || !Number.isSafeInteger(incident.version + 1)) {
    throw new Error('Incident version conflict');
  }
  if (nextState[incident.state] !== command.state) throw new Error('Invalid incident transition');

  const evidence = command.evidenceSha256;
  if (evidence !== undefined && !/^[0-9a-f]{64}$/.test(evidence)) {
    throw new Error('Invalid incident evidence digest');
  }
  if ((command.responsePlan !== undefined && command.state !== 'TRIAGED')
      || (command.resolution !== undefined && command.state !== 'RESOLVED')) {
    throw new Error('Incident decision is immutable outside its transition');
  }
  const responsePlan = command.responsePlan?.trim() ?? incident.responsePlan;
  const resolution = command.resolution?.trim() ?? incident.resolution;
  if ((responsePlan?.length ?? 0) > 4096 || (resolution?.length ?? 0) > 4096) {
    throw new Error('Incident decision is too long');
  }
  if (command.state === 'TRIAGED' && !responsePlan) throw new Error('Incident response plan required');
  if (command.state === 'RESOLVED' && (!command.resolution?.trim() || !evidence)) {
    throw new Error('Incident result and evidence required');
  }
  return {
    incident: {
      ...incident,
      state: command.state,
      version: incident.version + 1,
      evidence: evidence ? [...new Set([...incident.evidence, evidence])] : incident.evidence,
      responsePlan,
      resolution,
    },
    notice: { incidentId: incident.id, state: command.state },
  };
}
