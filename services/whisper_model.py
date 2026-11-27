# Copyright (c) 2025 Stephen G. Pope
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, write to the Free Software Foundation, Inc.,
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.



import os
import gc
import ctypes
import logging
import threading
import whisper

logger = logging.getLogger(__name__)

WHISPER_UNLOAD_AFTER_JOB = os.environ.get('WHISPER_UNLOAD_AFTER_JOB', 'false').lower() == 'true'
WHISPER_IDLE_UNLOAD_SECONDS = int(os.environ.get('WHISPER_IDLE_UNLOAD_SECONDS', 0))

# The model never leaves this module, so unloading it actually frees it.
_model = None
# Held for the whole transcription: jobs never share the model (word_timestamps
# installs hooks on it), peaks never stack, and idle unload never hits a running job.
_lock = threading.RLock()
_idle_timer = None


def _release_memory():
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass  # not glibc (e.g. local Windows/macOS dev): gc only


def _unload_locked(reason):
    global _model
    if _model is None:
        return
    _model = None
    _release_memory()
    logger.info(f"Unloaded Whisper model ({reason})")


def _idle_unload():
    with _lock:
        if threading.current_thread() is not _idle_timer:
            return  # superseded by a newer job's timer
        _unload_locked(f"idle {WHISPER_IDLE_UNLOAD_SECONDS}s")


def transcribe(media_path, **options):
    """Transcribe with the shared Whisper model. Serialized; frees memory afterwards."""
    global _model, _idle_timer
    with _lock:
        if _idle_timer is not None:
            _idle_timer.cancel()
            _idle_timer = None
        try:
            if _model is None:
                model_size = os.environ.get('WHISPER_MODEL_SIZE', 'base')
                logger.info(f"Loading Whisper model: {model_size}")
                _model = whisper.load_model(model_size)
            return _model.transcribe(media_path, **options)
        finally:
            if WHISPER_UNLOAD_AFTER_JOB:
                _unload_locked("job finished")
            else:
                _release_memory()
                if WHISPER_IDLE_UNLOAD_SECONDS > 0:
                    _idle_timer = threading.Timer(WHISPER_IDLE_UNLOAD_SECONDS, _idle_unload)
                    _idle_timer.daemon = True
                    _idle_timer.start()
