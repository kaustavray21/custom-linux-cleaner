# Learning Docker with Disk Cleaner

This guide teaches Docker by containerising the **headless scanner** of this app
(`python3 -m disk_cleaner scan`). You write and run every command yourself. Each exercise has:

- **Goal**: what you're building
- **Learn**: the Docker concepts involved
- **Hints**: open them only when stuck
- **Check yourself**: how to know you got it right

The desktop window stays on your machine. Exercise 8 shows why GUI apps are awkward in containers.

> Before you start: install Docker Engine from the official Ubuntu instructions
> (docs.docker.com → Install → Ubuntu), then follow the *post-install* page so you can run
> `docker` without `sudo`. Your disk is nearly full: Docker images live in `/var/lib/docker`,
> and Disk Cleaner will show how much space they take (as "System software / Docker").

---

## 0. Warm-up: images, containers, and where the space goes

**Goal:** run your first container and see what Docker stores on disk.

**Learn:** *image* (a read-only template) vs *container* (a running/stopped instance of an
image), `docker run`, `docker ps -a`, `docker images`, `docker system df`.

1. Run `hello-world`. Run it again. How many containers exist now (`docker ps -a`)? Why?
2. Run `docker system df`. What are the four kinds of things Docker uses space for?
3. Remove the stopped containers, then the image.

<details><summary>Hints</summary>

- Every `docker run` creates a **new** container unless you pass `--rm`.
- `docker rm <id>`, `docker rmi <image>`, or `docker container prune`.
</details>

**Check yourself:** `docker ps -a` and `docker images` are empty again, and you can explain why
`docker run` twice left two containers behind.

---

## 1. Your first Dockerfile

**Goal:** an image called `disk-cleaner` that runs `python3 -m disk_cleaner --help`.

**Learn:** `FROM`, `WORKDIR`, `COPY`, `ENTRYPOINT` vs `CMD`, `docker build -t`, build context.

Write a `Dockerfile` in the repo root. The scanner needs only Python 3 (no GTK), so pick a small
official Python base image. Copy only the `disk_cleaner/` package in.

<details><summary>Hints</summary>

- `python:3.12-slim` is a good base. Check its size afterwards with `docker images`.
- Use `ENTRYPOINT ["python3", "-m", "disk_cleaner"]` and `CMD ["--help"]`, so that
  `docker run disk-cleaner scan` replaces just the CMD part.
- The `.` at the end of `docker build -t disk-cleaner .` is the *build context*: the folder
  whose files `COPY` can see.
</details>

**Check yourself:** `docker run --rm disk-cleaner` prints the help text, and you can explain the
difference between `ENTRYPOINT` and `CMD`.

---

## 2. `.dockerignore` and the build context

**Goal:** make builds faster and keep junk out of the image.

**Learn:** the build context is sent in full to the Docker daemon, and `.dockerignore` filters it.

1. Build again and note the "transferring context" size in the output.
2. Add a `.dockerignore` that excludes `.git`, `tests/`, `__pycache__`, `*.db`.
3. Build again and compare.

**Check yourself:** the context transfer is smaller, and `docker run --rm --entrypoint ls disk-cleaner -R /app`
(or your WORKDIR) shows no tests or git files.

---

## 3. Scan your computer from inside a container (bind mounts)

**Goal:** the container scans your **real** home folder, read-only.

**Learn:** containers have their own filesystem; *bind mounts* (`-v /host/path:/container/path:ro`)
let them see host folders; `:ro` means read-only.

1. Run `docker run --rm disk-cleaner scan --root /home`. What does it find, and why so little?
2. Now bind-mount your home folder read-only at `/host/home` and scan `/host/home`.

<details><summary>Hints</summary>

- `-v "$HOME":/host/home:ro`. Quote the path: your project path has a space in it, and
  the same can happen with home folder paths.
- Try deleting a file through the mount (`docker run ... sh -c 'rm /host/home/x'`) and read the error.
</details>

**Check yourself:** the scan reports roughly the same size as the app shows for your home folder,
and you can explain why the container can't change anything there.

**Think about it:** inside the container, your home folder is `/host/home/ricky`, not `/home/ricky`.
Look at `Classifier([...homes])` in `disk_cleaner/cli.py:run_scan`. Which rules (`.cache`, `.pyenv`,
…) stop matching? *Stretch:* add an environment variable (say `DISK_CLEANER_HOMES`) that
`run_scan` reads, and pass it with `-e`. That's your first code change made for a container.

---

## 4. Keep the results: volumes vs bind mounts

**Goal:** the saved scan survives after the container is removed.

**Learn:** *named volumes* (`docker volume create`, managed by Docker) vs *bind mounts*
(a host folder you choose). The app reads `DISK_CLEANER_DATA` to decide where `scan.db` goes.

1. Run a scan with `-e DISK_CLEANER_DATA=/data` and a **named volume** mounted at `/data`.
2. Run a second container that only lists `/data`. Is `scan.db` there?
3. Repeat with a **bind mount** to a folder in your home, e.g. `~/docker-scans`. Open the
   result with the desktop app: `DISK_CLEANER_DATA=~/docker-scans ./run.sh`.

**Check yourself:** you can say where a named volume physically lives (`docker volume inspect`)
and when you'd pick each option.

---

## 5. Users and file ownership

**Goal:** files written by the container belong to you, not root.

**Learn:** containers run as root by default; `--user "$(id -u):$(id -g)"`; the `USER`
instruction in a Dockerfile.

1. Look at the owner of `~/docker-scans/scan.db` from exercise 4. Can you delete it without `sudo`?
2. Fix it with `--user`. Then make the image itself use a non-root user.

**Check yourself:** `ls -l ~/docker-scans` shows your user as the owner.

---

## 6. Smaller, faster images

**Goal:** understand layers and shrink the image.

**Learn:** each instruction is a layer (`docker history disk-cleaner`); layer caching (why `COPY`
order matters); slim vs alpine bases; multi-stage builds.

1. Change one line of `scanner.py` and rebuild. Which steps were cached?
2. Try `python:3.12-alpine`. Do the tests still pass inside it?
   (`docker run --rm --entrypoint python3 disk-cleaner -m unittest discover -s tests -t .`.
   You'll have to stop ignoring `tests/` for this one.)
3. Compare sizes in `docker images`.

**Check yourself:** you can explain why a smaller image isn't always better (musl vs glibc,
debugging tools).

---

## 7. Docker Compose: a scheduled scanner

**Goal:** `docker compose up -d` starts a scanner that rescans every 24 hours.

**Learn:** `compose.yaml` (services, volumes, environment, `restart:`), `docker compose logs`, `down`.

Write a `compose.yaml` with one service built from your Dockerfile, the read-only home bind mount,
the data volume, and a command that loops: scan, then sleep 24 h.

<details><summary>Hints</summary>

- `command: ["sh", "-c", "while true; do python3 -m disk_cleaner scan --root /host/home; sleep 86400; done"]`
  (adjust it to use your ENTRYPOINT).
- `restart: unless-stopped` brings it back after a reboot.
- Compare this with the systemd timer the app installed (`systemctl --user cat disk-cleaner-scan.timer`).
  Which approach is simpler on a single laptop, and which would you use on a server?
</details>

**Check yourself:** `docker compose logs -f` shows a finished scan, and `docker compose down`
stops it without deleting the volume (and you know which flag *would* delete it).

---

## 8. Stretch: the desktop window in a container

**Goal:** find out why GUI apps are hard to containerise.

Try running `./run.sh` in a container based on `ubuntu:25.10` with
`gir1.2-webkit2-4.1 python3-gi` installed. You'll need to pass the Wayland socket
(`$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY`) or X11 socket, and environment variables. Write down
everything you had to share with the host. That list is the reason desktop apps usually ship
as Flatpak or Snap instead.

---

## 9. Clean up, and look at it with Disk Cleaner

1. Run `docker system df -v`, then `docker system prune` (read what it says before confirming).
   What does `-a` add? What does `--volumes` add?
2. Rescan with Disk Cleaner and compare the "Docker" entry before and after.

> Version 2 of Disk Cleaner will list Docker images, containers, volumes and build cache
> directly. When you get there, you'll already know what each of them is.
