# First walkthrough

Open the program with the launcher and go to «Primeros pasos» in the «?» footer menu (or «Inicio» in advanced mode).
The welcome screen in «Nuevo chat» also shows the «Primeros pasos» card, and the program starts in test mode (no
spending).

1. **Connect an app or model.** Press «Conectar una app» to open «Apps y modelos». To detect apps on this computer,
   choose «Buscar una vez» in «Buscar apps en este equipo», or configure a model provider there.
2. **Activate an app.** If an installed app that can do jobs was detected, press «Activar una app» to open «Apps y
   modelos» and turn it on yourself with «Activar». If none is installed (or only a live-conversation app is installed),
   this step is marked as not applicable and skipped. An app activated only for live conversations does not complete it.
3. **Install or create an office.** In a repository checkout, «Primeros pasos» offers «Instalar la oficina de ejemplo»;
   it is copied only when you press that button, not when the program opens. You can also press «Crear o importar una
   oficina» to open «Oficinas» and create one or import your own from a file. In an installed copy of the framework,
   the example office is not available, so import or create your own in «Oficinas». The example leaves its teams
   proposed, and you approve them in «Oficinas»; the card that installs an office you import or create also approves
   the teams it lists.
4. **Try in test mode.** Press «Hacer una prueba» («Probar en Mock» in advanced mode). With the example office
   installed, it opens the «Menú» area; otherwise it opens «Nuevo chat», where you can choose an area to try. Wait
   until it finishes («Cuando termine, verás el documento en la conversación», or «en el hilo» in advanced
   mode), then review and approve the document in its
   conversation.
5. **Run with your own data.** Once the trial finishes, press «Pasar a modelos reales», confirm the notice, and reopen
   the launcher to apply the change (you can switch back with «Volver al modo de prueba» in simple mode or «Volver a
   Mock» in advanced mode). Then press «Correr con tus datos» to open «Nuevo chat» and save the resulting document.

`primer-recorrido.json` stores the times of the steps the program detects as done. It is kept in the application's local
folder and never leaves your computer.
