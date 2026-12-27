import { auth } from "../api";
import { $, setView, worm } from "../family";
import { navigate } from "../router";

export function drawLogin(): void {
  setView(`<main class="door"><div class="band"><h1>Bookworm</h1>${worm(28)}</div>
    <form id="login-form">
      <label class="field">Username<input name="username" autocomplete="username" autocapitalize="none" required /></label>
      <label class="field">Password<input name="password" type="password" autocomplete="current-password" required /></label>
      <p class="note bad" role="alert"></p>
      <div class="btns" style="margin-top:8px"><button class="btn main" id="submit-btn">Sign in</button></div>
      <button type="button" class="switch-mode">Create an account</button>
    </form></main>`);

  const form = $<HTMLFormElement>("#login-form")!, submit = $<HTMLButtonElement>("#submit-btn")!;
  const other = $(".switch-mode")!, note = $(".note", form)!;
  let creating = false;

  other.onclick = () => {
    creating = !creating;
    submit.textContent = creating ? "Create account" : "Sign in";
    other.textContent = creating ? "I already have an account" : "Create an account";
    $<HTMLInputElement>("[name=password]", form)!.autocomplete = creating ? "new-password" : "current-password";
    note.textContent = "";
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    const data = new FormData(form), username = String(data.get("username")).trim(), password = String(data.get("password"));
    note.textContent = "";
    submit.disabled = true;
    try {
      if (creating) await auth.register(username, password);
      await auth.login(username, password);
      navigate("/library");
    } catch (err) {
      note.textContent = err instanceof TypeError ? "Couldn’t reach Bookworm." : (err as Error).message;
      submit.disabled = false;
    }
  };
}
