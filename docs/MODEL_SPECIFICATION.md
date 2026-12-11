# Periastra CoolOps — Mathematical & Physical Model Specification (`v0.5.0`)

**Document Status:** Frozen Engineering Specification for Release `v0.5.0`  
**Evidence Tier:** `NUMERICAL_SPECIFICATION` (Independent numerical cross-validation complete; physical facility measurement validation **PENDING FIRST INSTRUMENTED FACILITY PARTNER**).

---

## 1. Scope & Evidence Classification

Every equation in `periastra_coolops` is implemented in pure Python `float64` (zero third-party runtime dependencies) so independent engineers can inspect every line of code without proprietary black-box binaries.

| Layer | Module | Governing Formulation | Validation Tier |
| :--- | :--- | :--- | :--- |
| Fluid Thermophysics | `thermophysics.py` | ASHRAE PG25/PG30 & IAPWS-95 DI water property fits; Gnielinski `Nu(Re,Pr)`; Haaland `f(Re)`; AHRI 550/590 part-load chiller COP; Magnus dew-point; evaporative tower WUE | `ANALYTICAL_STANDARD_CORRELATION` |
| Coupled Rack Steady-State | `physics.py` | Exact 2×2 Newton–Raphson fixed-point solver coupling CMOS exponential leakage, JEDEC HBM4 `2^(ΔT/10)` refresh power, hydraulic ΔP, and Gouy–Stodola entropy generation | `NUMERICAL_CONSERVATION` (`< 1e-15` 1st-Law) |
| N+1 Fault Transient ODE | `physics.py` | 2nd-order Heun (RK2) 3-state ODE (`T_cool`, `T_j`, `T_hbm`) over 180 s CDU pump-trip / chiller-loss failover | `NUMERICAL_CONSERVATION` (`< 1e-3` integral closure) |
| 3D Conjugate Heat Transfer | `cfd3d.py` | Structured finite-volume CHT (`72 × 28 × 14` default; refined `108 × 40 × 18`) with Gauss–Seidel SOR + 18-tray ORv3 manifold Kirchhoff solver | `NUMERICAL_CROSS_VALIDATION` (`GCI = 0.037%`) |
| 2D Navier–Stokes + Energy | `cfd_ns.py` | Staggered MAC-grid incompressible Chorin projection Navier–Stokes (`Re_D` laminar/turbulent microchannel slice) + conjugate Cu-11000 wall conduction | `NUMERICAL_CROSS_VALIDATION` (`‖∇·u‖ = 3.64e-14`, `GCI = 0.984%`) |
| Multi-Horizon MPC + TES | `mpc.py`, `optimizer.py` | Exact 24-hour backward Bellman dynamic programming over TES SoC + joint `(T_sup, flow_frac, power_cap)` search subject to N+1 RK2 survival | `SIMULATION_INTERNAL` |
| Uncertainty & OOD Abstention | `uncertainty.py` | Root-sum-square instrument uncertainty propagation (95% / 99% UCB) + 3-sigma physics residual & envelope abstention (`REFUSE_RECOMMENDATION`) | `SIMULATION_BLIND_OOS_STRESS_TEST` |
| **Physical Operating Facility** | **Pending** | **Real DCIM/CDU/GPU telemetry calibration & blind physical test** | **`INDEPENDENT_PHYSICAL_MEASUREMENT = PENDING_FACILITY_PARTNER`** |

---

## 2. Governing Equations

### 2.1 Temperature-Dependent Fluid Properties & Microchannel Transport (`thermophysics.py`)
For PG25 (25% propylene glycol / 75% water by volume), PG30, or DI water at bulk temperature $T_b\in[10,65]\,^\circ\text{C}$, density $\rho(T_b)$, specific heat $c_p(T_b)$, dynamic viscosity $\mu(T_b)$, and thermal conductivity $k_f(T_b)$ follow quadratic/exponential correlations matched to ASHRAE Handbook Fundamentals and IAPWS-95.

For a skived Cu-11000 cold plate with $N_{\text{ch}}=84$ parallel microchannels of width $W_{\text{ch}}=0.50\text{ mm}$, height $H_{\text{ch}}=3.50\text{ mm}$, hydraulic diameter $D_h = \frac{2 W_{\text{ch}} H_{\text{ch}}}{W_{\text{ch}} + H_{\text{ch}}} = 0.875\text{ mm}$, channel length $L_{\text{ch}}=78\text{ mm}$:

$$\text{Re} = \frac{\rho u D_h}{\mu}, \qquad \text{Pr} = \frac{\mu c_p}{k_f}$$

- **Friction Factor $f(\text{Re})$:** Laminar rectangular duct $f = 78.2 / \text{Re}$ for $\text{Re} \le 2300$; turbulent Haaland explicit approximation for $\text{Re} > 3000$ with smooth cubic blending across $[2300, 3000]$:
  $$\frac{1}{\sqrt{f}} = -1.8 \log_{10}\!\left[\left(\frac{\epsilon / D_h}{3.7}\right)^{1.11} + \frac{6.9}{\text{Re}}\right], \quad \epsilon = 1.5\,\mu\text{m}$$
- **Nusselt Number $\text{Nu}(\text{Re}, \text{Pr})$:** Laminar developing flow $\text{Nu} = 5.45$ (constant heat flux, aspect ratio $7:1$) for $\text{Re} \le 2300$; turbulent Gnielinski correlation for $\text{Re} > 3000$:
  $$\text{Nu} = \frac{(f/8)(\text{Re}-1000)\text{Pr}}{1 + 12.7\sqrt{f/8}\,(\text{Pr}^{2/3}-1)}$$
- **Pressure Drop:** Total manifold + cold-plate drop scales with viscosity/friction ratio and fouling factor $\phi \in [0, 0.80]$:
  $$\Delta P = \Delta P_{\text{nom}} (1 + 0.85\,\phi) \frac{f(\text{Re})\,\rho u^2}{f_{\text{ref}}\,\rho_{\text{ref}} u_{\text{ref}}^2}$$

### 2.2 Coupled Electro-Thermal Silicon Fixed Point (`physics.py`)
At steady state, GPU junction temperature $T_j$ and HBM4 stack temperature $T_{\text{HBM}}$ satisfy the coupled nonlinear system:

$$P_{\text{leak}}(T_j) = P_{\text{leak},0} \exp\!\left[\alpha_{\text{leak}}(T_j - 65)\right], \qquad P_{\text{ref}}(T_{\text{HBM}}) = P_{\text{ref},0} \cdot 2^{(T_{\text{HBM}} - 65)/10}$$

$$P_{\text{GPU}} = P_{\text{dyn}}\,c_p^{\text{cap}} + P_{\text{leak}}(T_j) + P_{\text{HBM,dyn}}\,c_p^{\text{cap}} + P_{\text{ref}}(T_{\text{HBM}})$$

$$Q_{\text{liq}} = \eta_{\text{liq}} \left(N_{\text{GPU}} P_{\text{GPU}} + P_{\text{aux}}\right), \qquad \Delta T_{\text{cool}} = \frac{Q_{\text{liq}}}{\dot{m}\,c_p}$$

$$T_j = T_{\text{sup}} + 0.56\,\Delta T_{\text{cool}} + P_{\text{GPU}} \left(R_{\text{conv}} + R_{\text{cond}} + \Delta R_{\text{TIM}} + R_{\text{foul}}(\phi)\right)$$

$$T_{\text{HBM}} = T_{\text{sup}} + 0.62\,\Delta T_{\text{cool}} + P_{\text{GPU}} \left(1.04\,R_{\text{conv}} + R_{\text{cond}} + \Delta R_{\text{TIM}} + R_{\text{HBM,off}} + 1.08\,R_{\text{foul}}(\phi)\right)$$

Solved via exact analytical 2×2 Jacobian Newton–Raphson to residual $< 10^{-12}\,^\circ\text{C}$. If $\det(J) \le 0$, the thermal runaway bifurcation flag is asserted.

**Conservation Checks:**
- First Law (enthalpy balance): $\left|\dot{m} c_p (T_{\text{out}} - T_{\text{sup}}) - Q_{\text{liq}}\right| / Q_{\text{liq}} < 10^{-15}$.
- Second Law (Gouy–Stodola entropy generation): $\dot{S}_{\text{gen}} = \dot{m} c_p \ln\!\left(\frac{T_{\text{out}}+273.15}{T_{\text{sup}}+273.15}\right) - \frac{Q_{\text{liq}}}{T_j + 273.15} \ge 0$.

### 2.3 N+1 Failover Transient ODE (`physics.py`)
During a 1-of-$N$ CDU pump trip ($0 \le t \le 180\text{ s}$), coolant flow drops immediately to $\frac{N-1}{N} f_0$ for $35\text{ s}$ before standby VFD ramp recovery to $0.92 f_0$ by $t = 75\text{ s}$. Integrated via 2nd-order Heun (RK2):

$$C_{\text{loop}} \frac{d T_{\text{cool}}}{dt} = Q_{\text{liq}}(T_j, T_{\text{HBM}}) - \dot{m}(t) c_p \frac{T_{\text{cool}} - T_{\text{sup}}(t)}{0.56}$$

$$C_{\text{die}} \frac{d T_j}{dt} = \frac{T_{j,\text{eq}}(T_{\text{cool}}, T_j, T_{\text{HBM}}) - T_j}{R_{\text{GPU}}(t)}, \qquad C_{\text{die}} \frac{d T_{\text{HBM}}}{dt} = \frac{T_{\text{HBM,eq}}(T_{\text{cool}}, T_j, T_{\text{HBM}}) - T_{\text{HBM}}}{R_{\text{HBM}}(t)}$$

Survival requires $\max_t T_j(t) \le T_{j,\text{wall}}$ (`85.0 °C` for GB200 NVL72) and $\max_t T_{\text{HBM}}(t) \le T_{\text{HBM,wall}}$ (`85.0 °C` JEDEC HBM4).

### 2.4 Plant Heat Rejection & Chiller Model (`thermophysics.py`)
Dry-cooler free cooling fraction ramps linearly from $0$ to $1$ over $(T_{\text{sup}} + 0.45\Delta T_{\text{cool}}) - (T_{\text{amb}} + 4.5) \in [0, 7.5]\,^\circ\text{C}$. Remaining mechanical load is served by a centrifugal chiller whose full-load Carnot-scaled COP is derated by an AHRI 550/590 quadratic part-load ratio (PLR) curve. Cooling-tower evaporative water consumption uses wet-bulb latent fraction $0.76 + 0.008(T_{\text{wb}} - 15)$ with cycles of concentration $\text{CoC} = 4.5$.

### 2.5 MAC-Grid Incompressible Navier–Stokes + Energy CFD (`cfd_ns.py`)
On a staggered Marker-and-Cell (MAC) grid of the cold-plate channel-plus-copper-baseplate cross-section ($96 \times 42$ nominal, $144 \times 60$ fine), Chorin projection solves:

$$\rho\left(\frac{\partial \mathbf{u}}{\partial t} + (\mathbf{u}\cdot\nabla)\mathbf{u}\right) = -\nabla p + \mu_{\text{eff}}\nabla^2 \mathbf{u}, \qquad \nabla\cdot\mathbf{u} = 0$$

$$\rho c_p (\mathbf{u}\cdot\nabla T) = \nabla\cdot(k_{\text{eff}}\nabla T) \quad \text{(fluid)}, \qquad \nabla\cdot(k_{\text{Cu}}\nabla T) = 0 \quad \text{(solid baseplate)}$$

Divergence-free projection achieves $\|\nabla\cdot\mathbf{u}\|_\infty = 3.64 \times 10^{-14}\,\text{s}^{-1}$, First-Law closure $5.38 \times 10^{-11}$, and Roache Grid Convergence Index $\text{GCI} = 0.984\%$.

---

## 3. Equipment Parameters & Boundary Conditions (Default Reference: GB200 NVL72)

| Parameter | Symbol | Default Value | Source / Basis |
| :--- | :--- | :--- | :--- |
| Rack GPUs / Nominal IT | $N_{\text{GPU}}, P_{\text{nom}}$ | `72` GPUs, `120 kW` | NVIDIA GB200 NVL72 rack architecture |
| Liquid heat capture fraction | $\eta_{\text{liq}}$ | `0.88` (12% air-cooled) | Direct-to-chip DLC specification |
| Nominal rack coolant flow | $V_{\text{nom}}$ | `145 L/min` (`0.002417 m³/s`) | 18 trays × ~8.05 L/min per tray |
| Cold-plate baseplate | Cu-11000 | $k = 398\text{ W/(m·K)}$, 84 skived channels | C11000 electrolytic tough pitch copper |
| Nominal cold-plate + manifold ΔP | $\Delta P_{\text{nom}}$ | `145 kPa` (limit `260 kPa`) | ORv3 blind-mate UQD + microchannel manifold |
| Thermal junction / HBM4 walls | $T_{j,\text{wall}}, T_{\text{HBM,wall}}$ | `85.0 °C` / `85.0 °C` | Conservative JEDEC / OEM throttle envelope |
| Rack loop thermal capacitance | $C_{\text{loop}}$ | `295 kJ/K` | Rack manifold + CDU secondary hold-up volume |
| CDU pump hydraulic efficiency | $\eta_{\text{CDU}}$ | `0.68` | Variable-speed magnetically coupled centrifugal CDU |
| Chiller approach / evaporator pinch | $\Delta T_{\text{evap}}$ | `4.5 °C` | Plate-and-frame CDU + chilled-water plant |

---

## 4. Known Limitations, Failure Regimes & Unvalidated Operating Envelope

Per Section 1.8 & Section 3 of the Investor Technical Challenge, the following regimes are **explicitly outside the validated envelope** of `v0.5.0`:

| Limitation / Regime | Current Status in `v0.5.0` | Safeguard Implemented | Planned Resolution |
| :--- | :--- | :--- | :--- |
| **No Physical Operating Facility Data Yet** | All telemetry benchmarks use synthetic plant + injected drift/noise or numerical NS/FVM cross-validation. | Explicitly tagged `SIMULATION_*` in all JSON reports & UI banners. | Months 0–6: First instrumented shadow-mode facility partner. |
| **Single-Phase Liquid Only (No Boiling / Two-Phase)** | Model assumes liquid PG25/PG30/DI water below `58 °C` outlet; nucleate boiling / dry-out is NOT modeled. | `evaluate_ood_abstention()` hard-refuses (`REFUSE_RECOMMENDATION`) if $T_{\text{out}} > 58\,^\circ\text{C}$. | Out of scope for single-phase DLC; two-phase requires separate CHF solver. |
| **Chiller Surge, Minimum Turndown & Staging Hysteresis** | AHRI 550/590 curve is continuous; real multi-chiller plants have discrete staging deadbands and compressor surge lines. | Supervisory authority clamped to `±1.5 °C` around existing BMS baseline; plant PLC remains authoritative for chiller staging. | Site-specific commissioning calibration against plant BMS staging tables. |
| **Transient Hydraulic Water-Hammer & Valve Stiction** | Pressure drop is quasi-steady; sub-second acoustic pressure waves and actuator hysteresis are not modeled in the ODE. | `IndustrialSafetyGuard` enforces max slew `0.8 °C/step`, stuck-valve detection (`|cmd - meas| > 0.12`), and oscillation lockout. | Tune slew/deadband per site valve stroke specs during shadow pilot. |
| **Rack-to-Rack Air Recirculation (12% Air Fraction)** | Residual air-cooled components (switches, optics, PSUs) use lumped `AIR_CRAH_COP = 3.8` rather than room-scale air CFD. | Only liquid loop setpoint is advised; CRAH/CRAC aisle control stays under facility BMS. | Optional room-aisle sensor feed during multi-rack pilot. |
| **Unmodeled Dynamic Workload Bursts (< 10 s)** | Hourly MPC assumes quasi-steady power cap per control interval; millisecond AI collective bursts rely on die/loop thermal mass. | 180 s RK2 N+1 transient guard + UCB95 uncertainty buffer (`+0.035` fouling, `+0.0005 K/W` TIM). | High-frequency Redfish/DCGM 1–5 s polling loop in shadow mode. |
| **Severe Microchannel Fouling ($\phi > 0.45$)** | Beyond 45% channel occlusion, maldistribution across parallel microchannels becomes highly nonlinear and non-uniform. | `evaluate_ood_abstention()` refuses recommendations whenever $\phi > 0.45$ and flags maintenance alert. | Maintenance intervention (flush/filter replacement) required; not a software control regime. |
