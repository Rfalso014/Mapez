"""Secretos de Facturas, guardados CIFRADOS en el Administrador de credenciales de Windows (vía keyring).

- La clave de la API de Claude y la contraseña de MIG (para que el bot entre solo).
- Igual que las contraseñas de Accesos (secretos.py), pero con su propio nombre de servicio («BotWeb-Facturas») para no
  mezclarse con ellas: no aparecen en la lista de Accesos y no tocan su índice.
- NUNCA se devuelven a la pantalla, a los registros ni a un archivo: la interfaz solo sabe si están guardadas (y, de la
  clave de Claude, sus 4 últimos caracteres).
- El almacén es inyectable (`usar_almacen`) para que las pruebas no toquen el Administrador de credenciales real.
"""

import re

from .. import secretos

SERVICIO = "BotWeb-Facturas"
USUARIO = "anthropic_api_key"
USUARIO_MIG = "mig_contrasena"
_almacen = None


def usar_almacen(almacen):
    """Pruebas: un objeto con set_password / get_password / delete_password (p. ej. secretos.AlmacenMemoria())."""
    global _almacen
    _almacen = almacen


def _a():
    return _almacen if _almacen is not None else secretos._AlmacenKeyring()


def _poner(usuario, valor, que):
    try:
        _a().set_password(SERVICIO, usuario, valor)
    except secretos.ErrorSecreto:
        raise
    except Exception as e:  # noqa: BLE001
        raise secretos.ErrorSecreto("No se pudo guardar %s en el Administrador de credenciales: %s" % (que, e)) from e


def _leer(usuario):
    """El secreto en claro (SOLO para usarlo: crear el cliente de la API o escribirlo en la entrada de MIG), o None."""
    try:
        return _a().get_password(SERVICIO, usuario) or None
    except Exception:  # noqa: BLE001
        return None


def _quitar(usuario):
    try:
        _a().delete_password(SERVICIO, usuario)
    except Exception:  # noqa: BLE001  (no estaba)
        pass


# ------------------------------------------------------------------ clave de Claude
def guardar(valor):
    clave = re.sub(r"\s+", "", str(valor or ""))
    if not clave:
        raise ValueError("Escribe la clave")
    if not clave.startswith("sk-ant-") or len(clave) < 30:
        raise ValueError("Eso no parece una clave de Claude (empieza por «sk-ant-»)")
    _poner(USUARIO, clave, "la clave")


def obtener():
    return _leer(USUARIO)


def estado():
    clave = obtener()
    return {"guardada": bool(clave), "final": clave[-4:] if clave else ""}


def borrar():
    _quitar(USUARIO)


# ------------------------------------------------------------------ contraseña de MIG
# El usuario de MIG no es secreto (va en los ajustes); la contraseña sí: solo la lee el registrador de MIG para
# escribirla en su pantalla de entrada.
def guardar_mig(valor):
    clave = str(valor or "")
    if not clave.strip():
        raise ValueError("Escribe la contraseña de MIG")
    _poner(USUARIO_MIG, clave, "la contraseña")


def obtener_mig():
    return _leer(USUARIO_MIG)


def estado_mig():
    return {"guardada": bool(obtener_mig())}


def borrar_mig():
    _quitar(USUARIO_MIG)
