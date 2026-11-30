import { useState } from 'react';
import { api, type SadaStatus } from './api';
import { Btn, Card, Field, inputClass, Kicker, Title } from '@sada/ui';

interface SadaPanelProps {
  sada: SadaStatus | null;
  sadaKind: string;
  onSadaKindChange: (kind: string) => void;
  onSadaChange: (status: SadaStatus) => void;
  onStatusMessage: (msg: string) => void;
}

export function SadaPanel({
  sada,
  sadaKind,
  onSadaKindChange,
  onSadaChange,
  onStatusMessage,
}: SadaPanelProps) {
  const [sadaUrl, setSadaUrl] = useState('');
  const [sadaUser, setSadaUser] = useState('');
  const [sadaPass, setSadaPass] = useState('');
  const [sadaConnecting, setSadaConnecting] = useState(false);

  const selectClass = `${inputClass} select-chevron`;

  const handleConnect = async () => {
    if (!sadaUrl.trim() || !sadaUser.trim() || !sadaPass) return;
    setSadaConnecting(true);
    try {
      const res = await api.sadaConnect(sadaUrl.trim(), sadaUser.trim(), sadaPass);
      onSadaChange(res);
      setSadaPass('');
      onStatusMessage(`Connecté à ${res.url}.`);
    } catch (e) {
      onStatusMessage(String(e));
    } finally {
      setSadaConnecting(false);
    }
  };

  const handleSelectMosque = async (mosqueId: number) => {
    try {
      const res = await api.sadaSelectMosque(mosqueId);
      onSadaChange(res);
      onStatusMessage('Mosquée sélectionnée sur Sadā.');
    } catch (e) {
      onStatusMessage(String(e));
    }
  };

  const handleDisconnect = async () => {
    try {
      const res = await api.sadaDisconnect();
      onSadaChange(res);
      onStatusMessage('Déconnecté de Sadā.');
    } catch (e) {
      onStatusMessage(String(e));
    }
  };

  return (
    <Card>
      <Kicker>Publication</Kicker>
      <Title>Instance Sadā</Title>
      {sada?.connected ? (
        <div className="mt-3 space-y-3">
          <div className="rounded-[8px] border border-line bg-paper/60 px-3 py-2 text-[0.88rem]">
            <p className="m-0 font-semibold text-deeper">{sada.url}</p>
            <p className="m-0 mt-0.5 text-[0.8rem] text-muted">
              {sada.user?.name || sada.user?.username || 'Connecté'}
              {sada.mosque?.name ? ` · ${sada.mosque.name}` : ''}
            </p>
          </div>
          {sada.mosques.length > 1 && (
            <Field label="Mosquée cible">
              <select
                className={selectClass}
                value={sada.mosque?.id ? String(sada.mosque.id) : ''}
                onChange={(e) => e.target.value && handleSelectMosque(Number(e.target.value))}
              >
                <option value="">Choisir une mosquée</option>
                {sada.mosques.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name || `Mosquée #${m.id}`}
                  </option>
                ))}
              </select>
            </Field>
          )}
          <Field label="Type d'envoi">
            <select
              className={selectClass}
              value={sadaKind}
              onChange={(e) => onSadaKindChange(e.target.value)}
            >
              <option value="dars">Dars / cours</option>
              <option value="khutbah">Khutbah</option>
            </select>
          </Field>
          <Btn variante="ghost" className="w-full" onClick={handleDisconnect}>
            Déconnecter
          </Btn>
        </div>
      ) : (
        <div className="mt-3 space-y-2.5">
          <Field label="Adresse de l'instance">
            <input
              className={inputClass}
              placeholder="https://sada.exemple.fr"
              value={sadaUrl}
              onChange={(e) => setSadaUrl(e.target.value)}
            />
          </Field>
          <Field label="Identifiant">
            <input
              className={inputClass}
              placeholder="admin"
              value={sadaUser}
              onChange={(e) => setSadaUser(e.target.value)}
            />
          </Field>
          <Field label="Mot de passe">
            <input
              type="password"
              className={inputClass}
              value={sadaPass}
              onChange={(e) => setSadaPass(e.target.value)}
            />
          </Field>
          <Btn
            className="w-full"
            disabled={sadaConnecting || !sadaUrl.trim() || !sadaUser.trim() || !sadaPass}
            onClick={handleConnect}
          >
            {sadaConnecting ? 'Connexion…' : 'Connecter'}
          </Btn>
        </div>
      )}
    </Card>
  );
}
