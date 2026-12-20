use std::{
    fs,
    io::{self, Write},
    mem::{size_of, zeroed},
    os::windows::{
        io::{AsRawHandle, FromRawHandle, OwnedHandle},
        process::CommandExt,
    },
    path::PathBuf,
    process::{Child, ChildStdin, ChildStdout, Command, Stdio},
    ptr::null,
    sync::{Arc, Mutex},
};
use windows_sys::Win32::System::{
    JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    },
    Threading::CREATE_NO_WINDOW,
};

/// Closing the last handle also releases the sidecar's UVC processes if the shell crashes.
fn containment() -> io::Result<OwnedHandle> {
    // SAFETY: a non-null result transfers one handle. The initialized structure and size
    // passed to SetInformationJobObject have the matching Windows SDK layout.
    unsafe {
        let raw = CreateJobObjectW(null(), null());
        if raw.is_null() {
            return Err(io::Error::last_os_error());
        }
        let job = OwnedHandle::from_raw_handle(raw);
        let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = zeroed();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if SetInformationJobObject(
            raw,
            JobObjectExtendedLimitInformation,
            (&raw const limits).cast(),
            size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        ) == 0
        {
            return Err(io::Error::last_os_error());
        }
        Ok(job)
    }
}

#[derive(Clone)]
pub struct Control(Arc<Mutex<ChildStdin>>);

impl Control {
    pub fn send(&self, command: &str) -> io::Result<()> {
        let mut stream = self
            .0
            .lock()
            .map_err(|_| io::Error::other("invalid pipe"))?;
        writeln!(stream, "{command}")?;
        stream.flush()
    }
}

pub struct Engine {
    pub control: Control,
    pub events: ChildStdout,
    pub child: Child,
    pub _job: OwnedHandle,
}

pub fn data_home() -> io::Result<PathBuf> {
    let base = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .ok_or_else(|| io::Error::other("LOCALAPPDATA missing"))?;
    let path = base.join("Weber5").join("MotionCapture");
    fs::create_dir_all(&path)?;
    Ok(path)
}

pub fn start(simulate: bool) -> io::Result<Engine> {
    let sidecar = std::env::current_exe()?.with_file_name("motion-engine.exe");
    let workspace = data_home()?;
    let job = containment()?;
    let mut command = Command::new(sidecar);
    command
        .arg("--desktop")
        .current_dir(workspace)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW);
    if simulate {
        command.arg("--simulate");
    }
    let mut child = command.spawn()?;
    // SAFETY: both handles belong to the live objects above. Child starts in a
    // waiting state and only starts UVC workers after the authenticated UI connects.
    if unsafe { AssignProcessToJobObject(job.as_raw_handle(), child.as_raw_handle()) } == 0 {
        let error = io::Error::last_os_error();
        let _ = child.kill();
        let _ = child.wait();
        return Err(error);
    }
    let control = Control(Arc::new(Mutex::new(child.stdin.take().unwrap())));
    let events = child.stdout.take().unwrap();
    control.send("start")?;
    Ok(Engine {
        control,
        events,
        child,
        _job: job,
    })
}
