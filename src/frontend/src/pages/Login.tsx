import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import AppVersionLabel from "@/components/AppVersionLabel";
import BrandIdentity from "@/components/brand/BrandIdentity";
import { useAuthStore } from "@/store/authStore";
import { login, offerToSavePassword } from "@/services/auth";

export default function Login() {
  const navigate = useNavigate();
  const { setAuth } = useAuthStore();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    const data = new FormData(e.currentTarget);
    const submittedUsername = String(data.get("username") ?? "").trim();
    const submittedPassword = String(data.get("password") ?? "");
    try {
      const { tokens, user } = await login({
        username: submittedUsername,
        password: submittedPassword,
      });
      setAuth(tokens.access_token, tokens.refresh_token, user);
      offerToSavePassword(submittedUsername, submittedPassword);
      navigate("/");
    } catch (err: any) {
      setError(err.message || "Credenciais inválidas");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-card login-card--branded">
        <BrandIdentity variant="hero" />
        <form method="post" action="/login" autoComplete="on" onSubmit={handleSubmit}>
          <div className="form-group">
            <label htmlFor="username">Usuário</label>
            <input
              id="username"
              name="username"
              type="text"
              autoComplete="section-forensicauth username"
              autoCapitalize="none"
              spellCheck={false}
              required
            />
          </div>
          <div className="form-group">
            <label htmlFor="password">Senha</label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete="section-forensicauth current-password"
              required
            />
          </div>
          {error && (
            <div className="error-message" style={{ whiteSpace: "pre-wrap" }}>
              {error}
            </div>
          )}
          <button type="submit" disabled={loading}>
            {loading ? "Entrando..." : "Entrar"}
          </button>
        </form>
        <p className="login-footer">
          <Link to="/primeiro-acesso">Primeiro acesso — criar senha</Link>
        </p>
        <AppVersionLabel className="app-version app-version--login" />
      </div>
    </div>
  );
}
