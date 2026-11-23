import { makeStyles } from "@/src/theme";
import { Path, Rect, Svg, Text as SvgText } from "react-native-svg";

export function AgonLogo() {
  const styles = useStyles();

  return (
    <Svg
      width={108}
      height={98}
      viewBox="260 128 650 595"
      testID="agon-logo"
      accessibilityLabel="AGON, Força e Precisão"
      style={styles.logo}
    >
      <Rect x={260} y={128} width={650} height={595} rx={10} fill="#000000" />
      <Path d="M577 142 416 227v133l67 114h94V142Z" fill="#303134" />
      <Path d="m577 142 162 85v133l-68 114h-94V142Z" fill="#292A2D" />
      <Path d="m577 211-122 210 28 53 94-159V211Z" fill="#F4510B" />
      <Path d="m577 211 125 210-31 53-94-159V211Z" fill="#FF6A00" />
      <SvgText
        x={575}
        y={644}
        fill="#FF6A00"
        fontFamily="Arial"
        fontSize={164}
        fontWeight="900"
        textAnchor="middle"
        transform="translate(575 0) scale(1.2 1) translate(-575 0)"
      >
        AGON
      </SvgText>
      <SvgText
        x={575}
        y={704}
        fill="#F4510B"
        fontFamily="Arial"
        fontSize={39}
        fontWeight="700"
        textAnchor="middle"
        transform="translate(575 0) scale(1.4 1) translate(-575 0)"
      >
        FORÇA E PRECISÃO
      </SvgText>
    </Svg>
  );
}

const useStyles = makeStyles(() => ({
  logo: { borderRadius: 6, overflow: "hidden" },
}));