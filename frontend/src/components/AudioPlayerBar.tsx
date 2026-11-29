import React, { useEffect, useRef } from 'react';
import { SkipForward, Volume2, X } from 'lucide-react';
import type { PlayTrack } from '../types';

interface Props {
  playlist: PlayTrack[];
  currentIndex: number;
  onNext: () => void;
  onClose: () => void;
}

export const AudioPlayerBar: React.FC<Props> = ({ playlist, currentIndex, onNext, onClose }) => {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const track = playlist[currentIndex];

  useEffect(() => {
    if (track && audioRef.current) {
      audioRef.current.load();
      audioRef.current.play().catch(() => {});
    }
  }, [track]);

  if (!track) return null;

  return (
    <div className="fixed inset-x-0 bottom-0 z-40 border-t border-stone-200 bg-white/95 px-6 py-3 shadow-lg backdrop-blur-md">
      <div className="mx-auto flex max-w-7xl items-center justify-between gap-4">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-amber-100 text-amber-700">
            <Volume2 className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold text-stone-900">
              {track.title}
              {playlist.length > 1 && (
                <span className="ml-2 text-xs font-normal text-stone-400">
                  ({currentIndex + 1}/{playlist.length})
                </span>
              )}
            </div>
            {track.subtitle && <div className="truncate text-xs text-stone-500">{track.subtitle}</div>}
          </div>
        </div>

        <div className="flex flex-1 items-center justify-end gap-3">
          <audio
            ref={audioRef}
            controls
            onEnded={onNext}
            className="h-9 w-full max-w-md"
            src={track.url}
          />
          {playlist.length > 1 && currentIndex < playlist.length - 1 && (
            <button
              onClick={onNext}
              className="rounded-lg border border-stone-200 p-2 text-stone-600 hover:bg-stone-100"
              title="下一句"
            >
              <SkipForward className="h-4 w-4" />
            </button>
          )}
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>
    </div>
  );
};
