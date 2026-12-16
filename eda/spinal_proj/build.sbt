ThisBuild / scalaVersion := "2.13.15"
ThisBuild / organization := "org.openxirang"

val spinalVersion = "1.10.2a"

lazy val root = (project in file("."))
  .settings(
    name := "xr-spinal-cnt",
    fork := true,
    libraryDependencies ++= Seq(
      "com.github.spinalhdl" %% "spinalhdl-core" % spinalVersion,
      "com.github.spinalhdl" %% "spinalhdl-lib" % spinalVersion,
      "org.scalatest" %% "scalatest" % "3.2.19" % Test
    ),
    scalacOptions ++= Seq("-deprecation", "-feature"),
    addCompilerPlugin("com.github.spinalhdl" %% "spinalhdl-idsl-plugin" % spinalVersion)
  )
