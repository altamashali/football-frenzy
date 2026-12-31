"use strict";

const username = document.getElementById("username");
const randomButton = document.getElementById("random-username");
const randomStatus = document.getElementById("random-status");

// The note is about the generated name, so it goes once the name is edited.
username.addEventListener("input", () => {
  randomStatus.textContent = "";
});

randomButton.addEventListener("click", async () => {
  randomButton.disabled = true;
  randomStatus.textContent = "";
  try {
    const response = await fetch("/api/random-username");
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    username.value = result.username;
    randomStatus.textContent = `${result.username} is available.`;
  } catch {
    randomStatus.textContent = "Couldn't get a username. Try again, or type your own.";
  } finally {
    randomButton.disabled = false;
    randomButton.focus();
  }
});
