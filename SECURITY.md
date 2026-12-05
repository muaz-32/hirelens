# Security

HireLens is a free, open-source project run by one person. If you find a security problem, such as a way to read someone else's batch, bypass a limit, run code on the server, or steer a score with text in a resume, please report it privately:

- **Use GitHub's private reporting:** [Report a vulnerability](https://github.com/muaz-32/hirelens/security/advisories/new).
- Don't open a public issue, and don't include real people's resumes or personal data.

Please include what you found, how to reproduce it, and what an attacker could do with it. I'll reply as soon as I can and credit you in the fix unless you'd rather not be named.

Prompt-injection techniques that get past the detector but **don't** change the score are still welcome as reports. Open a regular issue for those, with a made-up resume.

## Scope

- In scope: the code in this repository and the live site at https://hirelens-0pt5.onrender.com.
- Out of scope: denial of service through volume, attacks on the hosting providers (Render, Neon, Groq, Google), and social engineering.
