"""Lifetime-bound process trees, never discovered by name, port, or saved PID."""
import os
import signal
import subprocess


class OwnedProcess:
    def __init__(self, command, **kwargs):
        self.job = None
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes as w
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.CreateJobObjectW.restype = w.HANDLE
            k.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
            k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
            k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
            k.CloseHandle.argtypes = [w.HANDLE]
            class Basic(ctypes.Structure):
                _fields_ = [('process', ctypes.c_int64), ('job', ctypes.c_int64), ('flags', w.DWORD),
                            ('min', ctypes.c_size_t), ('max', ctypes.c_size_t), ('active', w.DWORD),
                            ('affinity', ctypes.c_size_t), ('priority', w.DWORD), ('scheduling', w.DWORD)]
            class Info(ctypes.Structure):
                _fields_ = [('basic', Basic), ('io', ctypes.c_uint64 * 6),
                            ('process_memory', ctypes.c_size_t), ('job_memory', ctypes.c_size_t),
                            ('peak_process', ctypes.c_size_t), ('peak_job', ctypes.c_size_t)]
            self.kernel = k
            self.job = k.CreateJobObjectW(None, None)
            if not self.job:
                raise ctypes.WinError(ctypes.get_last_error())
            info = Info(); info.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE
            if not k.SetInformationJobObject(self.job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                k.CloseHandle(self.job); self.job = None
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                # Assign before any user code runs, including Python's Windows venv wrapper.
                self.process = subprocess.Popen(command, creationflags=0x08000004, **kwargs)
                if not k.AssignProcessToJobObject(self.job, int(self.process._handle)):
                    raise ctypes.WinError(ctypes.get_last_error())
                resume = ctypes.WinDLL('ntdll').NtResumeProcess
                resume.argtypes = [w.HANDLE]; resume.restype = ctypes.c_long
                if resume(int(self.process._handle)) != 0:
                    raise RuntimeError('Could not resume owned process')
            except BaseException:
                if hasattr(self, 'process'):
                    self.process.kill(); self.process.wait()
                k.CloseHandle(self.job); self.job = None
                raise
        else:
            self.process = subprocess.Popen(command, start_new_session=True, **kwargs)

    def stop(self):
        if os.name == 'nt':
            if self.job:
                self.kernel.CloseHandle(self.job); self.job = None
        elif self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait(timeout=15)
