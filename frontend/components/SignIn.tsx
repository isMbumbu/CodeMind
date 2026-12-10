import { LOGIN_URL, type Me } from "../lib/api";
import { Icon } from "./Icon";

/** The sign-in button: a plain link, because the OAuth flow is a full-page redirect. */
export function SignInButton({
  label = "Sign in with GitHub",
  compact = false,
}: {
  label?: string;
  compact?: boolean;
}) {
  return (
    <a
      className={`btn btn-primary ${compact ? "btn-sm" : ""}`}
      href={LOGIN_URL}
    >
      <Icon name="github" size={14} /> {label}
    </a>
  );
}

/** Shown when an anonymous visitor has used their free questions, or tries to index. */
export function SignInCard({
  title,
  message,
}: {
  title: string;
  message: string;
}) {
  return (
    <section className="signin-card" aria-label={title}>
      <div>
        <h3>{title}</h3>
        <p>{message}</p>
        <p className="signin-fine">
          New here? Signing in with GitHub creates your account. CodeMind reads
          only your public GitHub profile.
        </p>
      </div>
      <SignInButton />
    </section>
  );
}

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** Sidebar footer: who is signed in and how many questions are left. */
export function AccountBox({
  me,
  onLogout,
}: {
  me: Me | null;
  onLogout: () => void;
}) {
  if (!me) return null;
  if (!me.auth_enabled) {
    // Local mode: everything works without an account. The button explains what is missing.
    return (
      <div className="account account-local">
        <p className="account-usage">
          <b>Local mode</b> · sign-in not set up
        </p>
        <SignInButton compact label="Sign in" />
      </div>
    );
  }
  const { usage, user } = me;
  if (!user) {
    return (
      <div className="account">
        <p className="account-usage">
          {usage.remaining ? (
            <>
              <b>{plural(usage.remaining, "free question")}</b> left
            </>
          ) : (
            "Free questions used"
          )}
        </p>
        <SignInButton compact label="Sign in" />
      </div>
    );
  }
  return (
    <div className="account">
      {user.avatar_url ? (
        // eslint-disable-next-line @next/next/no-img-element -- a 24px avatar from GitHub's CDN
        <img
          className="account-avatar"
          src={user.avatar_url}
          alt=""
          width={24}
          height={24}
        />
      ) : (
        <span className="account-avatar" aria-hidden="true">
          {user.login.slice(0, 1).toUpperCase()}
        </span>
      )}
      <div className="account-who">
        <span className="account-login">{user.login}</span>
        <span className="account-usage">
          {usage.limit === null ? (
            <>
              Unlimited questions
              {me.is_admin && <span className="tag account-admin">admin</span>}
            </>
          ) : (
            `${usage.remaining ?? 0} of ${usage.limit} questions left today`
          )}
        </span>
      </div>
      <button
        type="button"
        className="icon-btn"
        aria-label="Sign out"
        title="Sign out"
        onClick={onLogout}
      >
        <Icon name="logout" size={15} />
      </button>
    </div>
  );
}
