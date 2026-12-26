//! Which addresses this program will open.

/// "Jarvis.name.ts.net/#talk", or however it was typed or pasted, as "https://jarvis.name.ts.net". None if it isn't on Tailscale. This PC itself is let through for trying it out.
pub fn tidy(typed: &str) -> Option<String> {
    let typed = typed.trim().trim_start_matches('\u{feff}').to_ascii_lowercase();
    let (plain, rest) = match typed.split_once("://") {
        Some(("https", rest)) => (false, rest),
        Some(("http", rest)) => (true, rest),
        Some(_) => return None,
        None => (false, typed.as_str()),
    };
    let host = rest.split(['/', '?', '#']).next()?;
    let (name, port) = host.split_once(':').unwrap_or((host, ""));
    if !port.chars().all(|c| c.is_ascii_digit()) || port.len() > 5 || host.ends_with(':') {
        return None;
    }
    if name == "localhost" || name == "127.0.0.1" {
        return Some(format!("http://{host}"));
    }
    let fine = name.split('.').all(|part| !part.is_empty() && !part.starts_with('-') && part.chars().all(|c| c.is_ascii_alphanumeric() || c == '-'));
    (fine && !plain && name.ends_with(".ts.net") && name.split('.').count() >= 4).then(|| format!("https://{host}"))
}

/// Whether an address is a page of the app at home, and not of a site whose name only begins the same way.
pub fn belongs(to: &str, home: &str) -> bool {
    to.get(..home.len()).is_some_and(|start| start.eq_ignore_ascii_case(home)) && matches!(to.as_bytes().get(home.len()), None | Some(b'/' | b'?' | b'#'))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn addresses() {
        for typed in ["jarvis.tail1.ts.net", " https://Jarvis.tail1.ts.net/#talk\r\n", "jarvis.tail1.ts.net/", "\u{feff}jarvis.tail1.ts.net"] {
            assert_eq!(tidy(typed).as_deref(), Some("https://jarvis.tail1.ts.net"), "{typed}");
        }
        assert_eq!(tidy("http://127.0.0.1:47560/").as_deref(), Some("http://127.0.0.1:47560"));
        for typed in ["", "ts.net", ".ts.net", "a..ts.net", "evil.com", "jarvis.ts.net.evil.com", "http://jarvis.tail1.ts.net", "file:///c:/", "javascript:alert(1)", "https://me@evil.com", "x@jarvis.tail1.ts.net",
            "jarvis.tail1.ts.net:", "jarvis.tail1.ts.net:80a", "'jarvis.tail1.ts.net", "jarvis</script>.tail1.ts.net", "127.0.0.1.evil.com"] {
            assert_eq!(tidy(typed), None, "{typed}");
        }
    }

    #[test]
    fn at_home() {
        let home = "https://jarvis.tail1.ts.net";
        for to in ["https://jarvis.tail1.ts.net", "https://jarvis.tail1.ts.net/", "https://JARVIS.tail1.ts.net/#ask", "https://jarvis.tail1.ts.net?x"] {
            assert!(belongs(to, home), "{to}");
        }
        for to in ["https://jarvis.tail1.ts.net.evil.com/", "https://jarvis.tail1.ts.net:81/", "https://jarvis.tail1.ts.net@evil.com/", "http://jarvis.tail1.ts.net/", "https://evil.com/", "", "é"] {
            assert!(!belongs(to, home), "{to}");
        }
    }
}
