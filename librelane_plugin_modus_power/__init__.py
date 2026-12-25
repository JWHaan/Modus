# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""LibreLane plugin: power hard macros from a single layer of stripes.

Modus.PowerMacros draws the stripes, Modus.CheckPowerGrid then measures the
finished grid. Modus.CompareMagicErrors holds Magic's report against the
errors that are known inside the memories. All are placed in the flow by
config.json, see config_fragment.json.
"""

import glob
import os
from decimal import Decimal

from librelane.common import aggregate_metrics
from librelane.config import Variable
from librelane.steps import (
    Odb,
    OdbpyStep,
    OpenROAD,
    OpenROADStep,
    Step,
    StepException,
)

from . import known_errors, macro_stripes

HERE = os.path.dirname(os.path.abspath(__file__))
METRIC = "design__power_grid_violation__count"
MAGIC = "magic__drc_error__count"
KNOWN_ERRORS = os.path.join(HERE, "known_magic_errors.rpt")


def borrow(step, *names):
    """Use the variables of another step, so they are declared only once."""
    return [variable for variable in step.config_vars if variable.name in names]


def supply_nets(config):
    """The power nets and the ground nets, as LibreLane's own scripts do."""
    return (
        config["VDD_NETS"] or [config["VDD_PIN"]],
        config["GND_NETS"] or [config["GND_PIN"]],
    )


@Step.factory.register()
class PowerMacros(OdbpyStep):
    """
    Replaces the stripes that pdngen cut at the macros by whole stripes that
    lie on the supply pins of the macros.
    """

    id = "Modus.PowerMacros"
    name = "Power Macros"

    config_vars = (
        borrow(Odb.ApplyDEFTemplate, "FP_DEF_TEMPLATE")
        + borrow(
            OpenROAD.GeneratePDN,
            "PDN_VERTICAL_LAYER",
            "PDN_RAIL_LAYER",
            "PDN_VPITCH",
        )
        + [
            Variable(
                "MACRO_POWER_MAX_GAP",
                Decimal | None,
                "The longest distance between two stripes of one net inside a supply region of a macro. If unset, half of PDN_VPITCH is used.",
                units="µm",
            ),
        ]
    )

    def get_script_path(self):
        return os.path.join(HERE, "draw_power.py")

    def get_command(self):
        power, ground = supply_nets(self.config)
        if len(power) != 1 or len(ground) != 1:
            raise StepException(f"{self.id} supports one power and one ground net.")
        gap = self.config["MACRO_POWER_MAX_GAP"] or self.config["PDN_VPITCH"] / 2
        command = super().get_command() + [
            "--power",
            power[0],
            "--ground",
            ground[0],
            "--stripe-layer",
            self.config["PDN_VERTICAL_LAYER"],
            "--rail-layer",
            self.config["PDN_RAIL_LAYER"],
            "--max-gap",
            str(gap),
        ]
        if template := self.config["FP_DEF_TEMPLATE"]:
            command += ["--def-template", str(template)]
        for macro in (self.config["MACROS"] or {}).values():
            for name in macro.instances:
                command += ["--macro", name]
        return command


@Step.factory.register()
class CheckPowerGrid(OpenROADStep):
    """
    Repeats the grid check of OpenROAD.GeneratePDN on the finished grid and
    replaces its metrics, which were measured before the macros had power.
    """

    id = "Modus.CheckPowerGrid"
    name = "Check Power Grid"

    outputs = []

    def get_script_path(self):
        return os.path.join(HERE, "check_grid.tcl")

    def run(self, state_in, **kwargs):
        views, metrics = super().run(state_in, **kwargs)
        power, ground = supply_nets(self.config)
        try:
            for net in [*power, *ground]:
                metrics[f"{METRIC}__net:{net}"] = macro_stripes.count_violations(
                    net,
                    self.read(f"{net}-grid-status.txt"),
                    self.read(f"{net}-grid-errors.rpt"),
                )
        except (OSError, UnicodeError, macro_stripes.GridError) as error:
            raise StepException(f"{self.id}: {error}") from error
        return views, aggregate_metrics(metrics, {METRIC: (0, sum)})

    def read(self, name):
        with open(os.path.join(self.step_dir, name), encoding="utf8") as file:
            return file.read()


@Step.factory.register()
class CompareMagicErrors(Step):
    """
    Compares the report of Magic.DRC with known_magic_errors.rpt, the errors
    inside the two memories. Runs right after Magic.DRC and replaces its count
    by the number of differences: errors that the list does not have, and
    places of the list without an error. LibreLane's own checker comes next
    and fails if that is not 0.
    """

    id = "Modus.CompareMagicErrors"
    name = "Compare Magic Errors"

    inputs = []
    outputs = []

    def run(self, state_in, **kwargs):
        try:
            with open(self.find_report(), encoding="utf8") as file:
                report = file.read()
            with open(KNOWN_ERRORS, encoding="utf8") as file:
                known = file.read()
            total = known_errors.read_report(report)[2]
            if state_in.metrics.get(MAGIC) != total:
                raise known_errors.ReportError(
                    f"Magic.DRC counted {state_in.metrics.get(MAGIC)} boxes, its report has {total}"
                )
            new, missing = known_errors.compare(report, known)
        except (OSError, UnicodeError, known_errors.ReportError) as error:
            raise StepException(f"{self.id}: {error}") from error
        with open(os.path.join(self.step_dir, "differences.txt"), "w", encoding="utf8") as file:
            for kind, found in (("new", new), ("missing", missing)):
                for rule, box in found:
                    place = " ".join(f"{value / 1000:.3f}" for value in box)
                    file.write(f"{kind}: {place} um: {rule}\n")
        return {}, {
            MAGIC: len(new) + len(missing),
            f"{MAGIC}__all": total,
            f"{MAGIC}__new": len(new),
            f"{MAGIC}__missing": len(missing),
        }

    def find_report(self):
        """The one report of Magic.DRC in this run of the flow."""
        run_dir = os.path.dirname(os.path.abspath(self.step_dir))
        found = glob.glob(os.path.join(glob.escape(run_dir), "*-magic-drc", "reports", "drc.magic.rpt"))
        if len(found) != 1:
            raise known_errors.ReportError(f"expected one report of Magic.DRC, found {len(found)}")
        return found[0]
