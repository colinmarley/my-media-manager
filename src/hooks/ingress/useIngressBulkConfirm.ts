import { useState } from 'react';

export type BulkConfirmAction = 'accept' | 'dismiss';

type Params = {
  onAccept: () => Promise<void>;
  onDismiss: () => Promise<void>;
};

/** Holds the "are you sure?" step in front of the Inbox's bulk Accept and Dismiss. */
export default function useIngressBulkConfirm({ onAccept, onDismiss }: Params) {
  const [confirming, setConfirming] = useState<BulkConfirmAction | null>(null);

  const confirm = async () => {
    const action = confirming;
    setConfirming(null);
    if (action === 'accept') await onAccept();
    else if (action === 'dismiss') await onDismiss();
  };

  return {
    confirming,
    ask: (action: BulkConfirmAction) => setConfirming(action),
    cancel: () => setConfirming(null),
    confirm,
  };
}
