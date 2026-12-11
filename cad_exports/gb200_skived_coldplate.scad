// Periastra CoolOps v0.3.0 — Parametric GB200 NVL72 Skived-Fin Microchannel Cold Plate
// Units: millimeters (mm)

L_cp = 140.0;
W_cp = 110.0;
t_base = 2.2;
h_fin = 3.2;
t_lid = 1.5;
N_ch = 84;
w_ch = 0.35;
w_fin = 0.35;
L_ch = 104.0;
t_sub = 1.8;
t_die = 0.775;
t_tim = 0.14;

module gpu_package() {
    color([0.12, 0.36, 0.24])
        translate([6, 6, 0]) cube([L_cp-12, W_cp-12, t_sub]);
    for (s = [-1, 1]) {
        yc = W_cp/2 + s*23.0;
        color([0.18, 0.22, 0.28])
            translate([(L_cp-44.0)/2, yc-36.0/2, t_sub])
                cube([44.0, 36.0, t_die]);
        for (sx = [-1, 1], sy = [-1, 1]) {
            hx = sx < 0 ? (L_cp-44.0)/2 - 11.0 - 2 : (L_cp+44.0)/2 + 2;
            color([0.34, 0.42, 0.56])
                translate([hx, yc + sy*6.5 - 11.0/2, t_sub])
                    cube([11.0, 11.0, 0.72]);
        }
    }
    color([0.72, 0.75, 0.78])
        translate([14, 10, t_sub+t_die]) cube([L_cp-28, W_cp-20, t_tim]);
}

module skived_coldplate() {
    z0 = t_sub + t_die + t_tim;
    pitch = w_ch + w_fin;
    arr_w = N_ch*pitch + w_fin;
    y0 = (W_cp - arr_w)/2;
    x0 = (L_cp - L_ch)/2;
    color([0.82, 0.48, 0.28]) {
        translate([0, 0, z0]) cube([L_cp, W_cp, t_base]);
        for (k = [0 : N_ch]) {
            translate([x0, y0 + k*pitch, z0+t_base]) cube([L_ch, w_fin, h_fin]);
        }
        translate([0, 0, z0+t_base+h_fin]) cube([L_cp, W_cp, t_lid]);
    }
    color([0.16, 0.62, 0.88])
        translate([10, W_cp/2, z0+t_base+h_fin+t_lid]) cylinder(h=16.0, d=12.7, $fn=32);
    color([0.90, 0.36, 0.22])
        translate([L_cp-10, W_cp/2, z0+t_base+h_fin+t_lid]) cylinder(h=16.0, d=12.7, $fn=32);
}

gpu_package();
skived_coldplate();
