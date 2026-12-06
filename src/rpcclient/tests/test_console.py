import builtins
import importlib
import pkgutil
from enum import Enum

import IPython

import rpcclient
from rpcclient.client_manager import ClientManager
from rpcclient.clients.darwin import consts as darwin_consts
from rpcclient.clients.darwin.subsystems.hid import TouchEventType
from rpcclient.console import console as console_module
from rpcclient.console.console import Console, api_constants
from rpcclient.core.structs import consts as core_consts
from rpcclient.core.subsystems.sysctl import CTL, KERN


def test_api_constants_cover_the_consts_modules_and_subsystem_enums() -> None:
    constants = api_constants()
    for module in (core_consts, darwin_consts):
        for name in ("SIGKILL", "O_RDONLY", "AF_INET6", "SHUT_RDWR", "SANDBOX_FILTER_PATH", "COPYFILE_CLONE"):
            if hasattr(module, name):
                assert constants[name] == getattr(module, name)
    assert constants["VM_PROT_READ"] | constants["VM_PROT_WRITE"] == 3
    assert constants["UF_IMMUTABLE"] == darwin_consts.UF_IMMUTABLE
    assert constants["CTL"] is CTL
    assert constants["KERN"] is KERN
    assert constants["TouchEventType"] is TouchEventType
    assert constants["exc_mask_names"] is darwin_consts.exc_mask_names


def test_api_constants_leave_out_what_the_modules_only_import() -> None:
    constants = api_constants()
    assert not {"Enum", "IntEnum", "IntFlag", "auto"} & set(constants)
    assert not [name for name in constants if name.startswith("_")]


def test_api_constants_shadow_nothing() -> None:
    constants = api_constants()
    assert not [name for name in constants if hasattr(builtins, name)]
    assert not {"p", "symbols", "console", "mgr"} & set(constants)
    # a name both consts modules define has one value
    for name, value in vars(core_consts).items():
        if not name.startswith("_") and hasattr(darwin_consts, name):
            assert getattr(darwin_consts, name) == value


def test_shell_namespace_has_the_constants(monkeypatch) -> None:
    started = {}
    monkeypatch.setattr(IPython, "start_ipython", lambda config, user_ns: started.update(user_ns))
    monkeypatch.setattr(console_module, "run_in_loop", lambda coroutine: coroutine.close())
    monkeypatch.setattr("sys.argv", ["rpcclient"])
    manager = ClientManager()
    shell = Console(manager)
    shell.interactive(additional_namespace={"SIGKILL": "overridden"})
    assert started["console"] is shell
    assert started["mgr"] is manager
    assert started["SANDBOX_FILTER_PATH"] == darwin_consts.SANDBOX_FILTER_PATH
    assert started["KERN"] is KERN
    # what the caller passes wins over a constant
    assert started["SIGKILL"] == "overridden"


def test_api_constants_have_every_subsystem_enum() -> None:
    # a subsystem that gains an enum has to be added to ENUM_MODULES
    expected = {}
    for info in pkgutil.walk_packages(rpcclient.__path__, "rpcclient."):
        if ".subsystems." in info.name:
            module = importlib.import_module(info.name)
            for name, value in vars(module).items():
                if isinstance(value, type) and issubclass(value, Enum) and value.__module__ == info.name:
                    expected[name] = value
    constants = api_constants()
    assert expected
    assert {name: constants.get(name) for name in expected} == expected
