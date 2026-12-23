import type { ChannelEligibility } from '../../lib/api/projects';

const LABELS: Record<ChannelEligibility['requirements'][number]['requirement'], string> = {
  MODE: 'live mode is off',
  PROVIDER: 'no publishing provider',
  QUALIFICATION: 'provider not qualified',
  DESTINATION: 'no destination account',
  SCOPES: 'permissions not granted',
  RATE_LIMIT: 'no daily limit set',
  CHANNEL_RULES: 'channel limits not verified',
  CONSENT: 'no consent records',
  MONITORING: 'no monitoring',
  RECOVERY: 'no recovery plan',
  REVIEW: 'not reviewed',
};

/** Reported apart from readiness: work can be ready for a dry run while its channel cannot publish. */
export function describeEligibility(channel: ChannelEligibility): string {
  if (channel.eligible) return 'Can publish live';
  const missing = channel.requirements.filter((item) => !item.met).map((item) => LABELS[item.requirement]);
  return `Cannot publish live: ${missing.join(', ')}`;
}

export function LiveEligibilityList({ channels }: { channels: ChannelEligibility[] }) {
  if (channels.length === 0) return null;
  return (
    <div>
      <h3 className="text-xs text-zinc-500">Live publishing</h3>
      <ul>
        {channels.map((channel) => (
          <li key={channel.channel} className="text-xs py-1 flex flex-col">
            <span className="font-mono text-zinc-200">{channel.channel}</span>
            <span className={channel.eligible ? 'text-zinc-400' : 'text-amber-300 break-words'}>{describeEligibility(channel)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
