//! The Windows portable helper serves the whole desktop, not one socket.
//! Reserve the desktop mode before sending a successful login response.
use std::sync::Mutex;

static DESKTOP: Mutex<Desktop> = Mutex::new(Desktop {
    users: 0,
    ordinary: 0,
    pending: 0,
});

struct Desktop {
    users: usize,
    ordinary: usize,
    pending: usize,
}

pub(crate) struct Session {
    ordinary: bool,
    pending: bool,
}

impl Session {
    pub(crate) fn acquire(requested: bool, busy: impl FnOnce() -> bool) -> Option<Self> {
        let mut desktop = DESKTOP.lock().ok()?;
        let ordinary = !requested || desktop.ordinary > 0;
        if ordinary && (desktop.pending > 0 || busy()) {
            return None;
        }
        let pending = !ordinary;
        desktop.users += 1;
        desktop.ordinary += ordinary as usize;
        desktop.pending += pending as usize;
        Some(Self { ordinary, pending })
    }

    pub(crate) fn can_start(&self) -> bool {
        self.pending
    }

    pub(crate) fn started(&mut self) {
        if self.pending {
            DESKTOP.lock().unwrap().pending -= 1;
            self.pending = false;
        }
    }
}

// A late handshake after a cancelled or timed-out prompt must not attach to
// a desktop that has since admitted an ordinary session.
pub(crate) fn activate_helper(activate: impl FnOnce()) -> bool {
    let desktop = DESKTOP.lock().unwrap();
    if desktop.users == 0 || desktop.ordinary > 0 {
        return false;
    }
    activate();
    true
}

impl Drop for Session {
    fn drop(&mut self) {
        let mut desktop = DESKTOP.lock().unwrap();
        desktop.users -= 1;
        desktop.ordinary -= self.ordinary as usize;
        desktop.pending -= self.pending as usize;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ordinary_session_cannot_inherit_a_shared_helper() {
        let mut elevated = Session::acquire(true, || false).unwrap();
        assert!(elevated.can_start());
        assert!(Session::acquire(false, || false).is_none());
        assert!(activate_helper(|| {}));
        elevated.started();
        assert!(Session::acquire(false, || true).is_none());
        let after_denial = Session::acquire(false, || false).unwrap();
        assert!(!activate_helper(|| panic!("late helper")));
        drop(after_denial);
        drop(elevated);
        assert!(!activate_helper(|| panic!("no session")));
        assert!(Session::acquire(false, || true).is_none());
        let ordinary = Session::acquire(false, || false).unwrap();
        assert!(!ordinary.can_start());
        let concurrent = Session::acquire(true, || false).unwrap();
        assert!(!concurrent.can_start());
        drop(ordinary);
        drop(concurrent);
        assert!(Session::acquire(true, || false).unwrap().can_start());
    }
}
