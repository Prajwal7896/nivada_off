(() => {
    "use strict";

    if (window.__civixOrbLoaded) return;
    window.__civixOrbLoaded = true;

    const CDN = "https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js";
    const states = {
        idle:      { color: 0x00e5ff, secondary: 0x8855ff, speed: 0.65, pulse: 0.025 },
        hover:     { color: 0x33ecff, secondary: 0xb9a1ff, speed: 1.1, pulse: 0.04 },
        listening: { color: 0xa8f3ff, secondary: 0x00e5ff, speed: 1.7, pulse: 0.075 },
        thinking:  { color: 0x8855ff, secondary: 0x00e5ff, speed: 2.2, pulse: 0.045 },
        speaking:  { color: 0x00e5ff, secondary: 0xb9a1ff, speed: 1.9, pulse: 0.09 },
        success:   { color: 0x00ffcc, secondary: 0x00e5ff, speed: 1.2, pulse: 0.06 },
        error:     { color: 0xff9f1c, secondary: 0xff5e57, speed: 0.8, pulse: 0.02 }
    };

    let renderer, scene, camera, root, membrane, shell, core, halo;
    let ringA, ringB, particles, particleMaterial, resizeObserver;
    let currentState = "idle";
    let frame = 0;
    let lastTime = 0;
    let elapsed = 0;
    let active = true;
    let targetColor = null;
    let targetSecondary = null;
    let currentColor = null;
    let currentSecondary = null;

    function loadThree() {
        return new Promise((resolve, reject) => {
            if (window.THREE) return resolve();
            const script = document.createElement("script");
            script.src = CDN;
            script.onload = resolve;
            script.onerror = () => reject(new Error("Three.js could not be loaded"));
            document.head.appendChild(script);
        });
    }

    function fallback(container) {
        container.innerHTML = "";
        const orb = document.createElement("div");
        orb.className = "civix-orb-fallback";
        container.appendChild(orb);
    }

    function init(container) {
        targetColor = new THREE.Color(states[currentState].color);
        targetSecondary = new THREE.Color(states[currentState].secondary);
        currentColor = targetColor.clone();
        currentSecondary = targetSecondary.clone();

        scene = new THREE.Scene();
        camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100);
        camera.position.z = 4.1;

        renderer = new THREE.WebGLRenderer({
            alpha: true,
            antialias: true,
            powerPreference: "high-performance"
        });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75));
        renderer.setClearColor(0x000000, 0);
        renderer.toneMapping = THREE.ACESFilmicToneMapping;
        renderer.toneMappingExposure = 1.2;
        container.appendChild(renderer.domElement);

        scene.add(new THREE.AmbientLight(0x8ec5ff, 0.7));

        const key = new THREE.PointLight(0x00e5ff, 3.2, 12);
        key.position.set(2.5, 2.5, 3);
        scene.add(key);

        const rim = new THREE.PointLight(0x8855ff, 2.8, 12);
        rim.position.set(-2, -2, -2);
        scene.add(rim);

        root = new THREE.Group();
        scene.add(root);

        core = new THREE.Mesh(
            new THREE.SphereGeometry(0.39, 40, 40),
            new THREE.MeshBasicMaterial({
                color: 0xf4fcff,
                transparent: true,
                opacity: 0.94
            })
        );
        root.add(core);

        halo = new THREE.Mesh(
            new THREE.SphereGeometry(0.62, 40, 40),
            new THREE.MeshBasicMaterial({
                color: 0x00e5ff,
                transparent: true,
                opacity: 0.22,
                blending: THREE.AdditiveBlending,
                depthWrite: false
            })
        );
        root.add(halo);

        membrane = new THREE.Mesh(
            new THREE.SphereGeometry(0.82, 72, 72),
            new THREE.ShaderMaterial({
                uniforms: {
                    uTime: { value: 0 },
                    uColorA: { value: new THREE.Color(0x176bff) },
                    uColorB: { value: new THREE.Color(0x00e5ff) },
                    uSpeed: { value: 1 }
                },
                vertexShader: `
                    uniform float uTime;
                    uniform float uSpeed;
                    varying vec3 vNormal;
                    varying float vNoise;
                    void main() {
                        float n = sin(position.x * 5.0 + uTime * uSpeed)
                                * cos(position.y * 5.0 - uTime * uSpeed)
                                * sin(position.z * 4.0 + uTime);
                        vec3 p = position + normal * n * 0.065;
                        vNoise = n;
                        vNormal = normalize(normalMatrix * normal);
                        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
                    }
                `,
                fragmentShader: `
                    uniform vec3 uColorA;
                    uniform vec3 uColorB;
                    varying vec3 vNormal;
                    varying float vNoise;
                    void main() {
                        float fresnel = pow(1.0 - abs(dot(normalize(vNormal), vec3(0.0,0.0,1.0))), 1.8);
                        vec3 color = mix(uColorA, uColorB, smoothstep(-0.8,0.8,vNoise));
                        color += vec3(0.35,0.65,1.0) * fresnel;
                        gl_FragColor = vec4(color, 0.58 + fresnel * 0.35);
                    }
                `,
                transparent: true,
                blending: THREE.AdditiveBlending,
                depthWrite: false
            })
        );
        root.add(membrane);

        shell = new THREE.Mesh(
            new THREE.SphereGeometry(1.015, 64, 64),
            new THREE.MeshPhysicalMaterial({
                color: 0xdff8ff,
                metalness: 0.08,
                roughness: 0.055,
                transmission: 0.68,
                transparent: true,
                opacity: 0.36,
                ior: 1.48,
                clearcoat: 1,
                clearcoatRoughness: 0.04,
                depthWrite: false
            })
        );
        root.add(shell);

        const edge = new THREE.Mesh(
            new THREE.SphereGeometry(1.035, 64, 64),
            new THREE.ShaderMaterial({
                uniforms: {
                    uTime: { value: 0 },
                    uColor: { value: new THREE.Color(0x00e5ff) },
                    uSecondary: { value: new THREE.Color(0x8855ff) }
                },
                vertexShader: `
                    varying vec3 vNormal;
                    varying vec3 vView;
                    void main() {
                        vec4 mv = modelViewMatrix * vec4(position,1.0);
                        vNormal = normalize(normalMatrix * normal);
                        vView = normalize(-mv.xyz);
                        gl_Position = projectionMatrix * mv;
                    }
                `,
                fragmentShader: `
                    uniform float uTime;
                    uniform vec3 uColor;
                    uniform vec3 uSecondary;
                    varying vec3 vNormal;
                    varying vec3 vView;
                    void main() {
                        float f = pow(1.0 - max(dot(normalize(vNormal),normalize(vView)),0.0),2.5);
                        float shift = sin(uTime + vNormal.y * 4.0) * 0.5 + 0.5;
                        vec3 c = mix(uColor,uSecondary,shift * 0.6);
                        gl_FragColor = vec4(c * (0.5 + f * 2.0), f * 0.9 + 0.08);
                    }
                `,
                transparent: true,
                depthWrite: false
            })
        );
        root.add(edge);

        ringA = new THREE.Mesh(
            new THREE.TorusGeometry(1.2, 0.009, 12, 100),
            new THREE.MeshBasicMaterial({
                color: 0x00e5ff,
                transparent: true,
                opacity: 0.72,
                blending: THREE.AdditiveBlending
            })
        );
        ringA.rotation.set(1.05, 0.35, 0.2);
        root.add(ringA);

        ringB = new THREE.Mesh(
            new THREE.TorusGeometry(1.29, 0.006, 12, 100, Math.PI * 1.55),
            new THREE.MeshBasicMaterial({
                color: 0x8855ff,
                transparent: true,
                opacity: 0.65,
                blending: THREE.AdditiveBlending
            })
        );
        ringB.rotation.set(-0.8, 0.5, 1.1);
        root.add(ringB);

        const count = 100;
        const positions = new Float32Array(count * 3);
        for (let i = 0; i < count; i++) {
            const radius = 1.15 + Math.random() * 0.45;
            const theta = Math.random() * Math.PI * 2;
            const phi = Math.acos(Math.random() * 2 - 1);
            positions[i * 3] = radius * Math.sin(phi) * Math.cos(theta);
            positions[i * 3 + 1] = radius * Math.sin(phi) * Math.sin(theta);
            positions[i * 3 + 2] = radius * Math.cos(phi);
        }

        const geometry = new THREE.BufferGeometry();
        geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
        particleMaterial = new THREE.PointsMaterial({
            color: 0x00e5ff,
            size: 0.035,
            transparent: true,
            opacity: 0.85,
            blending: THREE.AdditiveBlending,
            depthWrite: false
        });
        particles = new THREE.Points(geometry, particleMaterial);
        root.add(particles);

        resizeObserver = new ResizeObserver(resize);
        resizeObserver.observe(container);
        resize();

        document.addEventListener("visibilitychange", () => {
            active = !document.hidden;
            if (active) lastTime = 0;
        });

        animate();
    }

    function resize() {
        if (!renderer) return;
        const host = renderer.domElement.parentElement;
        if (!host) return;
        const size = Math.max(1, Math.min(host.clientWidth, host.clientHeight));
        renderer.setSize(size, size, false);
        camera.aspect = 1;
        camera.updateProjectionMatrix();
    }

    function setState(name) {
        if (!states[name]) return;
        currentState = name;
        if (targetColor && targetSecondary) {
            targetColor.setHex(states[name].color);
            targetSecondary.setHex(states[name].secondary);
        }
        const launcher = document.getElementById("civix-assistant-launcher");
        if (launcher) launcher.dataset.state = name;
    }

    function animate(now = performance.now()) {
        frame = requestAnimationFrame(animate);
        if (!active || !renderer) return;

        const dt = lastTime ? Math.min((now - lastTime) / 1000, 0.05) : 0.016;
        lastTime = now;
        elapsed += dt;

        const cfg = states[currentState];
        currentColor.lerp(targetColor, Math.min(dt * 3.5, 1));
        currentSecondary.lerp(targetSecondary, Math.min(dt * 3.5, 1));

        membrane.material.uniforms.uTime.value = elapsed;
        membrane.material.uniforms.uSpeed.value = cfg.speed;
        membrane.material.uniforms.uColorA.value.copy(currentSecondary);
        membrane.material.uniforms.uColorB.value.copy(currentColor);

        const edge = root.children[4];
        edge.material.uniforms.uTime.value = elapsed;
        edge.material.uniforms.uColor.value.copy(currentColor);
        edge.material.uniforms.uSecondary.value.copy(currentSecondary);

        core.material.color.copy(currentSecondary);
        halo.material.color.copy(currentColor);
        ringA.material.color.copy(currentColor);
        ringB.material.color.copy(currentSecondary);
        particleMaterial.color.copy(currentColor);

        const pulse = Math.sin(elapsed * (currentState === "speaking" ? 12 : 3.2)) * cfg.pulse;
        const scale = 1 + pulse;
        root.scale.setScalar(scale);
        root.position.y = Math.sin(elapsed * 1.5) * 0.035;
        membrane.rotation.y += dt * cfg.speed * 0.22;
        membrane.rotation.x += dt * 0.08;
        shell.rotation.y -= dt * 0.045;
        ringA.rotation.z += dt * cfg.speed * 0.32;
        ringB.rotation.x -= dt * cfg.speed * 0.24;
        particles.rotation.y += dt * cfg.speed * 0.16;
        particles.rotation.x += dt * 0.05;

        renderer.render(scene, camera);
    }

    function start() {
        const container = document.getElementById("civix-orb-canvas-wrap");
        if (!container) return;
        loadThree()
            .then(() => {
                if (!container.isConnected) return;
                init(container);
                window.CivixOrb = { setState };
            })
            .catch(error => {
                console.warn("CIVIX 3D orb unavailable; using fallback.", error);
                fallback(container);
                window.CivixOrb = { setState };
            });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", start, { once: true });
    } else {
        start();
    }
})();
