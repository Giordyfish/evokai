//! The service this program carries: unpacked once per version, started, listened to, stopped.
//!
//! The service of the version before stays on disk. A version whose service does not start twice in a row hands over
//! to it, and it finds its own copy of the data (`evokai.desktop.data`): no network, nothing to download again.

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant};

use serde_json::Value;

const FIRST_ANSWER: Duration = Duration::from_secs(150);
const GOODBYE: Duration = Duration::from_secs(12);

pub fn unpacked(home: &Path, version: &str) -> PathBuf {
    home.join("engine").join(version)
}

fn whole(folder: &Path) -> bool {
    folder.join("complete").is_file()
}

/// Unpack this version's service, unless it is there already.
pub fn unpack(home: &Path, archive: &Path, version: &str) -> Result<PathBuf, String> {
    let target = unpacked(home, version);
    if whole(&target) {
        return Ok(target);
    }
    let part = home.join("engine").join(format!("{version}.part"));
    let _ = fs::remove_dir_all(&part);
    let _ = fs::remove_dir_all(&target);
    let run = || -> std::io::Result<()> {
        fs::create_dir_all(&part)?;
        let file = fs::File::open(archive)?;
        let mut tar = tar::Archive::new(zstd::stream::read::Decoder::new(file)?);
        tar.set_preserve_mtime(true);
        tar.unpack(&part)?;
        fs::write(part.join("complete"), version)?;
        fs::rename(&part, &target)
    };
    run().map_err(|e| format!("the service could not be unpacked: {e}"))?;
    Ok(target)
}

/// The newest whole service on disk that is not `version` (the one that worked last is kept by `tidy`).
pub fn previous(home: &Path, version: &str, works: Option<&str>) -> Option<PathBuf> {
    let works = works.filter(|w| *w != version)?;
    let folder = unpacked(home, works);
    whole(&folder).then_some(folder)
}

/// Remove the services of older versions: the one at work and the one to go back to stay.
pub fn tidy(home: &Path, keep: &[&str]) {
    let Ok(all) = fs::read_dir(home.join("engine")) else { return };
    for entry in all.flatten() {
        let name = entry.file_name();
        if !keep.iter().any(|k| name == **k) {
            let _ = fs::remove_dir_all(entry.path());
        }
    }
}

fn python(folder: &Path) -> PathBuf {
    if cfg!(windows) { folder.join("python").join("python.exe") } else { folder.join("python/bin/python3") }
}

fn command(folder: &Path, home: &Path, args: &[&str]) -> Command {
    let mut c = Command::new(python(folder));
    c.args(["-I", "-m", "evokai.cli", "desktop"]).args(args).current_dir(home).env("EVOKAI_DESKTOP_DIR", home);
    // What a package (an AppImage) sets for its own libraries must not reach another program.
    for name in ["LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONHOME", "PYTHONPATH", "SSL_CERT_FILE", "SSL_CERT_DIR"] {
        if std::env::var_os("APPIMAGE").is_some() || name.starts_with("PYTHON") {
            c.env_remove(name);
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(0x0800_0000); // no console window
    }
    c
}

/// Put the AI tools back as they were, with no service running.
pub fn restore(folder: &Path, home: &Path) {
    let _ = command(folder, home, &["restore"]).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status();
}

/// With no service coming back, let the sessions still open reach their providers without Evokai.
/// A service of before this one existed does not know the word, and nothing happens.
pub fn straight(folder: &Path, home: &Path) {
    let _ = command(folder, home, &["straight"]).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status();
}

/// Say in the terminal what would reach the AI providers now, with the service that is at work.
pub fn check(home: &Path) -> i32 {
    let works = crate::state::Remembered::read(home).works;
    let Some(folder) = works.map(|v| unpacked(home, &v)).filter(|f| whole(f)) else {
        eprintln!("Evokai Desktop has not been started on this computer yet: nothing is protected.");
        return 1;
    };
    let mut args = vec!["check"];
    if std::env::args().any(|a| a == "--json") {
        args.push("--json");
    }
    match command(&folder, home, &args).status() {
        Ok(done) => done.code().unwrap_or(1),
        Err(e) => {
            eprintln!("the check did not start: {e}");
            1
        }
    }
}

pub struct Engine {
    folder: PathBuf,
    home: PathBuf,
    child: Child,
    input: Option<ChildStdin>,
}

/// Start a service. Its messages arrive on the receiver, which closes when it ends.
pub fn start(folder: &Path, home: &Path) -> Result<(Engine, Receiver<Value>), String> {
    let mut child = command(folder, home, &["run", "--window"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("the service did not start: {e}"))?;
    let input = child.stdin.take();
    let output = child.stdout.take().ok_or("the service has no output")?;
    let (send, receive) = channel();
    std::thread::spawn(move || {
        for line in BufReader::new(output).lines() {
            let Ok(line) = line else { break };
            if let Ok(message) = serde_json::from_str::<Value>(&line)
                && message.get("event").is_some()
                && send.send(message).is_err()
            {
                break;
            }
        }
    });
    Ok((Engine { folder: folder.to_owned(), home: home.to_owned(), child, input }, receive))
}

/// Wait for the first answer of a service.
pub fn answer(messages: &Receiver<Value>, mut other: impl FnMut(Value)) -> Result<Value, String> {
    let until = Instant::now() + FIRST_ANSWER;
    loop {
        match messages.recv_timeout(until.saturating_duration_since(Instant::now())) {
            Ok(m) if m["event"] == "ready" => return Ok(m),
            Ok(m) if m["event"] == "failed" => {
                return Err(m["reason"].as_str().unwrap_or("the service stopped").to_owned());
            }
            Ok(m) => other(m),
            Err(RecvTimeoutError::Timeout) => return Err("the service did not answer in time".into()),
            Err(RecvTimeoutError::Disconnected) => return Err("the service stopped while starting".into()),
        }
    }
}

impl Engine {
    pub fn say(&mut self, message: &Value) {
        if let Some(input) = &mut self.input
            && (writeln!(input, "{message}").is_err() || input.flush().is_err())
        {
            self.input = None;
        }
    }

    /// Stop it: it puts the tools back first. One that does not leave in time is killed, and the tools are put back for it.
    pub fn stop(&mut self) {
        self.input = None; // the end of its input is how it knows
        let until = Instant::now() + GOODBYE;
        while Instant::now() < until {
            if !matches!(self.child.try_wait(), Ok(None)) {
                return;
            }
            std::thread::sleep(Duration::from_millis(40));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
        restore(&self.folder, &self.home);
        straight(&self.folder, &self.home);
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let p = std::env::temp_dir().join(format!("evokai-shell-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&p);
        fs::create_dir_all(&p).unwrap();
        p
    }

    fn archive(home: &Path) -> PathBuf {
        let path = home.join("engine.tar.zst");
        let mut tar = tar::Builder::new(zstd::stream::write::Encoder::new(fs::File::create(&path).unwrap(), 1).unwrap());
        let mut head = tar::Header::new_gnu();
        head.set_size(2);
        head.set_mode(0o755);
        tar.append_data(&mut head, "python/bin/python3", &b"hi"[..]).unwrap();
        tar.into_inner().unwrap().finish().unwrap();
        path
    }

    #[test]
    fn unpacks_once_and_goes_back_to_the_version_that_worked() {
        let home = scratch("unpack");
        let from = archive(&home);
        let one = unpack(&home, &from, "1.0.0").unwrap();
        assert!(one.join("python/bin/python3").is_file());
        assert_eq!(unpack(&home, Path::new("missing"), "1.0.0").unwrap(), one);
        unpack(&home, &from, "1.1.0").unwrap();
        assert_eq!(previous(&home, "1.1.0", Some("1.0.0")), Some(one));
        assert_eq!(previous(&home, "1.0.0", Some("1.0.0")), None);
        tidy(&home, &["1.1.0"]);
        assert_eq!(previous(&home, "1.1.0", Some("1.0.0")), None);
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn a_half_unpacked_service_is_unpacked_again() {
        let home = scratch("half");
        let from = archive(&home);
        fs::create_dir_all(unpacked(&home, "1.0.0").join("python")).unwrap();
        assert!(unpack(&home, &from, "1.0.0").unwrap().join("python/bin/python3").is_file());
        assert!(unpack(&home, Path::new("missing"), "2.0.0").is_err());
        fs::remove_dir_all(home).unwrap();
    }
}
